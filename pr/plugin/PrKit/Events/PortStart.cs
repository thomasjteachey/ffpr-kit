using System;
using HarmonyLib;
using Last.Defaine;

namespace PrKit.Events
{
    // A port's own New Game start: the hosted package's "start" (tools/snes_event_common.py start(): the event the SNES
    // game runs at a new game, when the mod changed it). The port's initialize_data rows (INT_START_MAP_ID,
    // INT_MAP_POINTIN: the game's own table) put the new game on the PR map where that event's first warp lands, so the
    // PR's own opening never runs; once that field is up, the VM runs the event there (its flags, party, items, jobs and
    // its warp), once. A save loaded from the title runs nothing. Game-agnostic: the event id, maps and point are data.
    // Harness: `snesev start` says what it found and did.
    public static class PortStart
    {
        static bool patched, pending;
        static float chosenAt;
        static int reservedFrames;
        const int ReservedWait = 30;       // frames on the start map with only a reserved script before it's dropped
        public static string State { get; private set; } = "no New Game yet";
        const float GiveUpAfter = 300f;    // seconds from New Game to the start map's field (naming screens included)

        public static void Enable(Harmony h)
        {
            if (patched) return;
            patched = true;
            var set = AccessTools.Method(typeof(Last.UI.KeyInput.TitleWindowController), "SetCommand");
            if (set == null) { State = "TitleWindowController.SetCommand not found: off"; Kit.Warn("[snesev] start: " + State); return; }
            h.Patch(set, prefix: new HarmonyMethod(typeof(PortStart), nameof(SetCommand_Prefix)));
        }

        public static void SetCommand_Prefix(TitleCommandId id)
        {
            if (id != TitleCommandId.NewGame) { pending = false; return; }
            var s = SnesEventRunner.Package?.Start;
            if (s == null) { State = "New Game: the package has no start (the game's own opening)"; return; }
            pending = true;
            reservedFrames = 0;
            chosenAt = UnityEngine.Time.realtimeSinceStartup;
            State = $"New Game: waiting for map {s.Map} to run event {s.Event}";
        }

        // every frame, from the host
        public static void Update()
        {
            if (!pending) return;
            var s = SnesEventRunner.Package?.Start;
            if (s == null) { pending = false; return; }
            if (UnityEngine.Time.realtimeSinceStartup - chosenAt > GiveUpAfter)
            {
                pending = false;
                State = $"New Game: map {s.Map} never came up in {GiveUpAfter:0} s (now map {MapScripts.MapId}): start event not run";
                Kit.Warn("[snesev] start: " + State);
                return;
            }
            if (FieldMaps.Active is not { } f || FieldMaps.MainGameState != Last.Management.SubSceneManagerMainGame.State.Player) return;
            if (s.Map >= 0 && f.MapId != s.Map) return;
            if (SnesEventRunner.Busy) return;
            // the title's New Game reserves the PR's own opening for the map it starts on; on the port's start map
            // nothing runs it, and it holds the interpreter (every script after it waits): once the field has stood
            // still a moment, it goes
            string dropped = "";
            if (MapScripts.ReservedOnly)
            {
                if (++reservedFrames < ReservedWait) return;
                if (MapScripts.CancelReserved()) dropped = "; the PR's reserved opening script dropped";
            }
            reservedFrames = 0;
            pending = false;
            if (!SnesEventRunner.Package.Events.TryGetValue(s.Event, out var addr))
            {
                State = $"New Game: the package has no event {s.Event}";
                Kit.Warn("[snesev] start: " + State);
                return;
            }
            var r = SnesEventRunner.Run(addr, s.SnesMap);
            State = $"New Game on map {f.MapId}: start event {s.Event}: {r}{dropped}";
            Kit.Info("[snesev] start: " + State);
        }
    }
}
