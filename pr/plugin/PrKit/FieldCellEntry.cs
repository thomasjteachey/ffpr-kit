using System;
using System.Linq;
using System.Reflection;
using System.Threading;
using HarmonyLib;
using Last.Entity.Field;
using Last.Management;
using Last.Map;
using UnityEngine;
using Observer = System.Action<(int MapId, int Revision, UnityEngine.Vector2Int From, UnityEngine.Vector2Int To, bool CanContinue)>;

namespace PrKit
{
    public static class FieldCellEntry
    {
        const string ServiceKey = "pr.ff6.field-cell-entry.v1";
        static Observer[] observers = Array.Empty<Observer>();
        static Step? moving, arrived;

        readonly record struct Step(IntPtr Controller, IntPtr Player, ActiveField Field, Vector2Int From, Vector2Int To);

        // Observe a changed cell after the native foot checks for that movement finish.
        public static bool Observe(Harmony harmony, Observer observer)
        {
            if (observer == null) throw new ArgumentNullException(nameof(observer));
            // (no list of games: a game whose FieldController lacks one of the three methods fails the hook group
            // below, and the caller gets false, as it did for a game left off the list)
            var domain = AppDomain.CurrentDomain;
            lock (domain)
            {
                if (domain.GetData(ServiceKey) is not Tuple<Action<Observer>> service)
                {
                    var start = Find("OnImmediatelyBeforeMoveing", typeof(FieldPlayer));
                    var arrive = Find(nameof(FieldController.OnPlayerMoveFinished), typeof(FieldEntity));
                    var finish = Find("OnPlayerFootMonitoringFinished", typeof(bool));
                    var report = new HookGroup(harmony, typeof(FieldCellEntry), "player cell entry")
                        .Add(start, prefix: nameof(BeginMove), priority: Priority.Last)
                        .Add(arrive, prefix: nameof(RecordArrival), priority: Priority.Last)
                        .Add(finish, prefix: nameof(TakeArrival), postfix: nameof(Notify), priority: Priority.Last)
                        .Apply();
                    service = Tuple.Create<Action<Observer>>(report.Success ? Subscribe : null);
                    domain.SetData(ServiceKey, service);
                }
                if (service.Item1 == null) return false;
                service.Item1(observer);
                return true;
            }
        }

        static MethodInfo Find(string name, Type arg)
        {
            var method = AccessTools.DeclaredMethod(typeof(FieldController), name, new[] { arg });
            if (method == null || (Hooks.ShortNativeCode(method) ?? Hooks.SharedWith(method, out _)) is not string reason)
                return method;
            Kit.Warn($"[patch] player cell entry: {name}: {reason}");
            return null;
        }

        static void Subscribe(Observer observer)
        {
            if (!observers.Contains(observer)) Volatile.Write(ref observers, observers.Append(observer).ToArray());
        }

        static Vector2Int Cell(FieldController controller, FieldEntity actor)
        {
            var position = controller.ConvertWorldPositionToCellPosition(actor.transform.position);
            return new Vector2Int(Mathf.RoundToInt(position.x), Mathf.RoundToInt(position.y));
        }

        static void BeginMove(FieldController __instance, FieldPlayer __0, bool __runOriginal)
        {
            if (Volatile.Read(ref observers).Length == 0) return;
            moving = null;
            if (!__runOriginal) return;
            try
            {
                if (__0 == null || __instance?.player?.Pointer != __0.Pointer ||
                    FieldMaps.MainGameState != SubSceneManagerMainGame.State.Player || MapScripts.Busy ||
                    FieldMaps.Active is not { } field || FieldMaps.Controller?.Pointer != __instance.Pointer) return;
                moving = new Step(__instance.Pointer, __0.Pointer, field, Cell(__instance, __0), default);
            }
            catch (Exception e) { Hooks.WarnOnce("FieldCellEntry.Begin", e); }
        }

        static void RecordArrival(FieldController __instance, FieldEntity __0, bool __runOriginal)
        {
            if (Volatile.Read(ref observers).Length == 0) return;
            var step = moving;
            moving = null;
            arrived = null;
            if (!__runOriginal || step is not { } started) return;
            try
            {
                if (__0?.Pointer != started.Player || __instance?.Pointer != started.Controller ||
                    FieldMaps.MainGameState != SubSceneManagerMainGame.State.Player || FieldMaps.Active != started.Field) return;
                var cell = Cell(__instance, __0);
                if (cell != started.From) arrived = started with { To = cell };
            }
            catch (Exception e) { Hooks.WarnOnce("FieldCellEntry.Arrive", e); }
        }

        static void TakeArrival(FieldController __instance, bool __runOriginal, out Step? __state)
        {
            __state = null;
            if (arrived is not { } step || __instance?.Pointer != step.Controller) return;
            arrived = null;
            if (__runOriginal) __state = step;
        }

        static void Notify(FieldController __instance, bool __0, Step? __state)
        {
            if (__state is not { } step) return;
            try
            {
                if (FieldMaps.Active != step.Field || __instance.player?.Pointer != step.Player) return;
                foreach (var observer in Volatile.Read(ref observers))
                {
                    try { observer((step.Field.MapId, step.Field.Revision, step.From, step.To, __0)); }
                    catch (Exception e) { Hooks.WarnOnce("FieldCellEntry." + observer.Method.Name, e); }
                }
            }
            catch (Exception e) { Hooks.WarnOnce("FieldCellEntry.Notify", e); }
        }
    }
}
