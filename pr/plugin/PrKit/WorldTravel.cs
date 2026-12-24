using System;
using HarmonyLib;
using Last.Entity.Field;
using Last.Management;
using Last.Map;
using UnityEngine;

namespace PrKit
{
    // Travel speeds of a mod's own on the world map (WorldTravelRules). The game ignores the dash button there: each of
    // FieldPlayerKeyController's key handlers and its step (OnTouchPadCallback) ask IMapAccessor.CheckCurrentWorldMap
    // first, so nobody runs on a world map and every vehicle has one speed.
    //
    // The speed is the player's entityMoveMagnification, which FieldPlayer.MoveTo sets from the move state at each step
    // (ChangeEntityMoveMagnificationByCurrentMoveState: 1.2 walking, 2.4 running and by ship, 1.8 on a chocobo, 4 by
    // airship; a tile takes 0.24 s / that). It is multiplied only within a step the player steers, so a scene that
    // moves the party or a vehicle keeps the game's own speed.
    public static class WorldTravel
    {
        public static WorldTravelRules Rules { get; private set; }
        public static float LastFactor { get; private set; } = 1;
        static bool held, steering;

        public static void Apply(Harmony h, WorldTravelRules rules)
        {
            bool first = Rules == null;
            Rules = rules;
            if (!first) return;
            var keys = typeof(FieldPlayerKeyController);
            Hooks.Patch(h, keys, "OnKeyDown", typeof(WorldTravel), postfix: nameof(Down_Postfix));
            Hooks.Patch(h, keys, "OnKey", typeof(WorldTravel), postfix: nameof(Down_Postfix));
            Hooks.Patch(h, keys, "OnKeyUp", typeof(WorldTravel), postfix: nameof(Up_Postfix));
            Hooks.Patch(h, keys, "OnTouchPadCallback", typeof(WorldTravel), prefix: nameof(Step_Prefix), finalizer: nameof(Step_Finalizer));
            Hooks.Patch(h, typeof(FieldPlayer), "ChangeEntityMoveMagnificationByCurrentMoveState", typeof(WorldTravel), postfix: nameof(Speed_Postfix));
            Harness.Register("travel", _ => State(), "travel: the world map speeds (the kit's WorldTravel) and the player's current one");
        }

        static bool OnWorldMap(FieldPlayerKeyController c)
        {
            var map = c.mapHandle;
            return map != null && map.CheckCurrentWorldMap();
        }

        public static void Down_Postfix(FieldPlayerKeyController __instance, FieldInputKey __0)
        {
            if (__0 == FieldInputKey.Dush && Hooks.IsA<FieldPlayerKeyController>(__instance)) held = true;
        }

        public static void Up_Postfix(FieldPlayerKeyController __instance, FieldInputKey __0)
        {
            if (__0 == FieldInputKey.Dush && Hooks.IsA<FieldPlayerKeyController>(__instance)) held = false;
        }

        public static void Step_Prefix(FieldPlayerKeyController __instance)
        {
            try { steering = Hooks.IsA<FieldPlayerKeyController>(__instance) && OnWorldMap(__instance); }
            catch (Exception e) { steering = false; Hooks.WarnOnce("travel.step", e); }
        }

        public static void Step_Finalizer() => steering = false;

        public static void Speed_Postfix(FieldPlayer __instance)
        {
            if (!steering || !Hooks.IsA<FieldPlayer>(__instance)) return;
            try
            {
                bool autoRun = (UserDataManager.Instance()?.Config?.IsAutoDash ?? 0) != 0;
                LastFactor = Rules.Factor((int)__instance.moveState, held, autoRun);
                if (LastFactor != 1) __instance.entityMoveMagnification *= LastFactor;
            }
            catch (Exception e) { Hooks.WarnOnce("travel.speed", e); }
        }

        static string State()
        {
            var p = UnityEngine.Object.FindObjectOfType<FieldMap>()?.fieldController?.player;
            return FormattableString.Invariant($"travel: run x{Rules.FootRun} vehicle x{Rules.Vehicle} slow x{Rules.VehicleSlow} airship slow x{Rules.AirshipSlow}; ") +
                   (p == null ? "no player" : FormattableString.Invariant($"{p.moveState} speed {p.entityMoveMagnification:0.##} (last factor {LastFactor:0.##}, dash button {(held ? "held" : "up")}) at {p.transform.localPosition.x / 16:0.##} {p.transform.localPosition.y / 16:0.##}, frame {Time.frameCount}"));
        }
    }
}
