using System;
using System.Collections.Generic;
using HarmonyLib;
using Last.Battle;
using Last.Battle.Function;
using Last.Systems;
using PopupObserver = System.Action<Last.Battle.BattleUnitData, Last.Battle.ViewDamageEntity, int, bool, bool, int,
    Last.Systems.HitType?, Last.Battle.Function.BattleBasicFunction>;
using ProbeFactory = System.Func<Last.Battle.BattleUnitData, int, bool, Last.Battle.ViewDamageEntity>;

namespace PrKit
{
    public enum DamagePopupKind { HpOrUnknown, MpDamage, MpRecovery }

    public readonly struct DamagePopup
    {
        public BattleUnitData Target { get; }
        public ViewDamageEntity View { get; }
        public int Value { get; }
        public bool IsRecovery { get; }
        public bool IsMiss { get; }
        public DamagePopupKind Kind { get; }
        public HitType? SourceHit { get; }
        public BattleBasicFunction SourceFunction { get; }

        internal DamagePopup(BattleUnitData target, ViewDamageEntity view, int value, bool recovery, bool miss,
            DamagePopupKind kind, HitType? sourceHit, BattleBasicFunction sourceFunction)
        {
            Target = target;
            View = view;
            Value = value;
            IsRecovery = recovery;
            IsMiss = miss;
            Kind = kind;
            SourceHit = sourceHit;
            SourceFunction = sourceFunction;
        }
    }

    // The view's factory omits hit type. Carry it only across the matching native call.
    public static class DamagePopups
    {
        public readonly struct Source
        {
            internal readonly IntPtr Target;
            internal readonly HitType? Hit;
            internal readonly BattleBasicFunction Function;
            internal readonly DamagePopupKind Kind;

            internal Source(BattleUnitData target, HitType hit, BattleBasicFunction function, bool recovery)
            {
                Target = target?.Pointer ?? IntPtr.Zero;
                Hit = hit;
                Function = function;
                Kind = Classify(hit, function, recovery);
            }
        }

        // Multiple source-built plugins may load this class. Only the first owns the Harmony
        // patches and thread-local context. The AppDomain contract uses shared game and BCL types.
        const string ServiceKey = "pr.battle.damage-popups.v1";
        const string HookName = "damage popup context";
        [ThreadStatic] static Source source;
        static readonly List<PopupObserver> observers = new List<PopupObserver>();
        static readonly HashSet<Action<DamagePopup>> registered = new HashSet<Action<DamagePopup>>();
        static ProbeFactory probeFactory;
        static readonly Type[] SourceArgs = { typeof(BattleUnitData), typeof(int), typeof(HitType), typeof(bool) };
        static readonly Type[] ViewArgs = { typeof(BattleUnitData), typeof(int), typeof(bool), typeof(bool) };

        public static HookReport Observe(Harmony h, Action<DamagePopup> observer)
        {
            if (observer == null) throw new ArgumentNullException(nameof(observer));
            lock (AppDomain.CurrentDomain)
            {
                if (AppDomain.CurrentDomain.GetData(ServiceKey) is not
                    ValueTuple<Action<PopupObserver>, ProbeFactory, int, int, int> service)
                {
                    var report = Install(h);
                    service = (Subscribe, CreateProbePopup, report.Installed, report.RequiredFailed, report.OptionalFailed);
                    AppDomain.CurrentDomain.SetData(ServiceKey, service);
                }
                var (subscribe, createProbe, installed, requiredFailed, optionalFailed) = service;
                probeFactory = createProbe;
                if (requiredFailed == 0 && registered.Add(observer))
                    subscribe((target, view, value, recovery, miss, kind, hit, function) =>
                        observer(new DamagePopup(target, view, value, recovery, miss, (DamagePopupKind)kind, hit, function)));
                return new HookReport(HookName, installed, requiredFailed, optionalFailed);
            }
        }

        static void Subscribe(PopupObserver observer) => observers.Add(observer);

        static HookReport Install(Harmony h)
        {
            var basic = Popup(typeof(BattleBasicFunction), SourceArgs);
            var group = new HookGroup(h, typeof(DamagePopups), HookName);
            if (basic != null && Hooks.ShortNativeCode(basic) is string reason)
            {
                Kit.Warn($"[patch] damage popup source: {reason}");
                basic = null;
            }
            return group
                .Add(basic, prefix: nameof(Begin), finalizer: nameof(End), optional: true)
                .Add(Popup(typeof(BattleUtility), ViewArgs), postfix: nameof(Created))
                .Apply();
        }

        // CreateDamageView starts with these parameters in every game: (unit, value, hit type, recovery) in the battle
        // function, (unit, value, recovery, miss) in the view's factory. Some remasters add parameters after those
        // (FF V: a MissType; FF II: whether the sound plays, in both), which the hooks leave alone.
        static System.Reflection.MethodInfo Popup(Type type, Type[] args)
        {
            System.Reflection.MethodInfo longer = null;
            foreach (var method in AccessTools.GetDeclaredMethods(type))
            {
                if (method.Name != "CreateDamageView") continue;
                var parameters = method.GetParameters();
                if (parameters.Length < args.Length) continue;
                bool match = true;
                for (int i = 0; i < args.Length && match; i++)
                    match = parameters[i].ParameterType == args[i];
                if (!match) continue;
                if (parameters.Length == args.Length) return method;
                longer ??= method;
            }
            return longer;
        }

        static DamagePopupKind Classify(HitType hit, BattleBasicFunction function, bool recovery)
        {
            switch ((int)hit)
            {
                case 5: return DamagePopupKind.MpDamage;
                case 6: return DamagePopupKind.MpRecovery;
                case 9: return recovery ? DamagePopupKind.MpRecovery : DamagePopupKind.MpDamage;
                case 4:
                    if (function?.TryCast<BattleFunction1>() != null && function.Value2 == 3)
                        return DamagePopupKind.MpRecovery;
                    break;
            }
            return DamagePopupKind.HpOrUnknown;
        }

        public static void Begin(BattleBasicFunction __instance, BattleUnitData __0, HitType __2, bool __3,
            out Source? __state)
        {
            __state = source;
            source = default;
            try
            {
                if (Hooks.IsA<BattleBasicFunction>(__instance))
                    source = new Source(__0, __2, __instance, __3);
            }
            catch (Exception e) { Hooks.WarnOnce("DamagePopups.Source", e); }
        }

        public static void End(Source? __state)
        {
            if (__state.HasValue) source = __state.Value;
        }

        public static void Created(BattleUnitData __0, int __1, bool __2, bool __3, ViewDamageEntity __result)
        {
            if (__0 == null || __result == null) return;
            var match = __0.Pointer == source.Target ? source : default;
            var previous = source;
            source = default;
            try
            {
                foreach (var observer in observers)
                {
                    try { observer(__0, __result, __1, __2, __3, (int)match.Kind, match.Hit, match.Function); }
                    catch (Exception e) { Hooks.WarnOnce("DamagePopups." + observer.Method.Name, e); }
                }
            }
            finally { source = previous; }
        }

        // a test's MP damage (or, recovery, MP healing) popup on target, observed as the game's own MP popups are
        public static ViewDamageEntity MakeProbePopup(BattleUnitData target, int value, bool recovery) =>
            probeFactory?.Invoke(target, value, recovery);

        static ViewDamageEntity CreateProbePopup(BattleUnitData target, int value, bool recovery)
        {
            var previous = source;
            try
            {
                source = new Source(target, (HitType)(recovery ? 6 : 5), null, recovery);
                return BattleUtility.CreateDamageView(target, value, recovery, false);
            }
            finally { source = previous; }
        }
    }
}
