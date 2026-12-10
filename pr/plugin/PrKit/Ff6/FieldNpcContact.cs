using System.Collections.Generic;
using HarmonyLib;
using Il2CppInterop.Runtime.InteropTypes;
using Last.Entity.Field;
using Last.Management;
using Last.Map;
using UnityEngine;

namespace PrKit.Ff6
{
    // Opt-in field NPC scripts activated by the player's blocked step into the NPC.
    public static class FieldNpcContact
    {
        static readonly Dictionary<int, HashSet<int>> scriptsByMap = new();

        public static void Apply(Harmony harmony, IReadOnlyDictionary<int, int[]> scripts)
        {
            bool install = scriptsByMap.Count == 0;
            foreach (var (map, ids) in scripts)
            {
                if (!scriptsByMap.TryGetValue(map, out var existing))
                    scriptsByMap[map] = existing = new HashSet<int>();
                existing.UnionWith(ids);
            }
            if (install && scriptsByMap.Count != 0)
                Hooks.Patch(harmony, typeof(FieldController), nameof(FieldController.OnPlayerHitCollider),
                            typeof(FieldNpcContact), postfix: nameof(OnPlayerHitCollider));
        }

        public static void OnPlayerHitCollider(FieldController __instance, FieldPlayer __0)
        {
            var player = __instance.player;
            if (player == null || __0 == null || player.Pointer != __0.Pointer ||
                !scriptsByMap.TryGetValue(MapScripts.MapId, out var scripts) || MapScripts.Busy)
                return;

            var game = Object.FindObjectOfType<global::MainGame>();
            var events = game?.eventProcedure;
            if (events == null || events.runAction != null ||
                game.CurrentState<SubSceneManagerMainGame.State>() != SubSceneManagerMainGame.State.Player)
                return;

            var direction = player.GetNormalizedMoveVector();
            if (direction == Vector2.zero) return;
            var position = player.transform.position;
            // The native collision callback looks one 16-pixel step ahead, correcting for map layers.
            var destination = __instance.GetOnChangeLayerPosition(position + (Vector3)(16f * direction));
            var cell = __instance.ConvertWorldPositionToCellPosition(destination);
            foreach (var entity in __instance.entityList)
            {
                var npc = entity?.TryCast<FieldNonPlayer>();
                if (npc == null || !npc.gameObject.activeInHierarchy || !npc.CanAction) continue;
                var property = npc.Property?.TryCast<PropertyNpc>();
                if (property == null || !scripts.Contains(property.ScriptId)) continue;
                var target = npc.transform.position;
                if (Mathf.Approximately(target.z, destination.z) &&
                    __instance.ConvertWorldPositionToCellPosition(target) == cell)
                {
                    if (events.RequestEntityAction(npc) != null && Harness.Active)
                        Kit.Info($"[field contact] map {MapScripts.MapId} script {property.ScriptId}");
                    return;
                }
            }
        }
    }
}
