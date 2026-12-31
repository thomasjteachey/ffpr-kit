using System;
using System.Collections.Generic;
using System.Text.Json;
using HarmonyLib;
using Last.Defaine;
using Last.Entity.Field;
using Last.Management;
using UnityEngine;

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
        public static bool Pending => pending;   // a New Game's start event hasn't begun yet
        static bool startsWithHiddenPlayer;
        static readonly FieldRenderMask playerMask = new FieldRenderMask(MaskPlayer);
        static readonly FieldRenderMask blackMask = new FieldRenderMask(MaskMap);
        static float chosenAt, blackAt;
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
            var hide = AccessTools.DeclaredMethod(typeof(FieldSpriteEntity), "Hide");
            if (hide != null) Hooks.Patch(h, hide, typeof(PortStart), postfix: nameof(Hide_Postfix));
        }

        public static void SetCommand_Prefix(TitleCommandId id)
        {
            ClearPlayerMask();
            ClearBlackMask();
            if (id != TitleCommandId.NewGame) { pending = false; return; }
            var s = SnesEventRunner.Package?.Start;
            if (s == null) { State = "New Game: the package has no start (the game's own opening)"; return; }
            pending = true;
            startsWithHiddenPlayer = HidesPlayerOnArrival(s);
            playerMask.Armed = startsWithHiddenPlayer;
            blackMask.Armed = SnesEventRunner.Dialect?.RoomsOpenBlack == true;
            reservedFrames = 0;
            chosenAt = UnityEngine.Time.realtimeSinceStartup;
            State = $"New Game: waiting for map {s.Map} to run event {s.Event}";
        }

        // The first map is loaded by PR before the opening event runs. If the SNES warp immediately hides
        // the leader, give the native player that initial state before the engine can draw the map.
        static bool HidesPlayerOnArrival(SnesEventPackage.StartInfo start)
        {
            var dialect = SnesEventRunner.Dialect;
            var package = SnesEventRunner.Package;
            if (dialect == null || dialect.PartyFirst < 0 || start.Warp < 0 || start.Warp >= package.Code.Length) return false;
            try
            {
                var reader = new SnesEventVm(dialect, package, SnesEventRunner.State, null);
                if (reader.Decode(start.Warp) is not { Prim: "warp", Size: > 0 } warp) return false;
                var next = reader.Decode(start.Warp + warp.Size);
                return next is { Prim: "actor", Actions: [{ Name: "hide" }] } && next.Object == dialect.PartyFirst
                    || next is { Prim: "actor_hide" } && next.Arg("obj") == dialect.PartyFirst;
            }
            catch (IndexOutOfRangeException) { return false; }
        }

        // before the field camera draws, while the start may hide the party: the party's looks on the start map
        static void MaskPlayer(FieldRenderMask mask)
        {
            if (!startsWithHiddenPlayer || SnesEventRunner.Package?.Start is not { } start || FieldMaps.Controller is not { } field) return;
            if (UserDataManager.Instance()?.CurrentMapId != start.Map && field.GetLoadMapData()?.MapId != start.Map) return;
            mask.HideAll(field.player);
        }

        // The SNES runs a new game's first event before it has loaded any map: the picture is black until the event shows one.
        // The remaster needs a map to stand on and lights it: that isn't drawn until the event has begun on a black picture.
        static void MaskMap(FieldRenderMask mask)
        {
            if (SnesEventRunner.Package?.Start is not { } start || FieldMaps.Controller is not { } field) return;
            if (UserDataManager.Instance()?.CurrentMapId == start.Map || field.GetLoadMapData()?.MapId == start.Map) mask.Blank();
        }

        static void ClearBlackMask()
        {
            blackMask.Restore();
            blackMask.Armed = false;
        }

        // The scripted Hide takes over from the pre-render mask once the opening interpreter reaches it.
        public static void Hide_Postfix(FieldSpriteEntity __instance)
        {
            if (startsWithHiddenPlayer && !pending && __instance.TryCast<FieldPlayer>() != null
                && MapScripts.Current?.StartsWith("snes_event_vm_", StringComparison.Ordinal) == true)
                ClearPlayerMask();
        }

        static void ClearPlayerMask()
        {
            playerMask.Restore();
            playerMask.Armed = false;
            startsWithHiddenPlayer = false;
        }

        // every frame, from the host
        public static void Update()
        {
            if (startsWithHiddenPlayer && !pending && (!SnesEventRunner.Busy
                || (FieldMaps.Active is { } field && field.MapId != SnesEventRunner.Package?.Start?.Map)))
                ClearPlayerMask();
            if (blackMask.Armed && !pending && (SnesEventPrHost.ScreenBlack || UnityEngine.Time.realtimeSinceStartup - blackAt > 1)) ClearBlackMask();
            if (!pending) return;
            var s = SnesEventRunner.Package?.Start;
            if (s == null) { pending = false; ClearPlayerMask(); ClearBlackMask(); return; }
            if (UnityEngine.Time.realtimeSinceStartup - chosenAt > GiveUpAfter)
            {
                pending = false;
                ClearPlayerMask();
                ClearBlackMask();
                State = $"New Game: map {s.Map} never came up in {GiveUpAfter:0} s (now map {MapScripts.MapId}): start event not run";
                Kit.Warn("[snesev] start: " + State);
                return;
            }
            if (FieldMaps.Active is not { } f || FieldMaps.MainGameState != Last.Management.SubSceneManagerMainGame.State.Player) return;
            if (s.Map >= 0 && f.MapId != s.Map) return;
            if (SnesEventRunner.Busy) return;
            // (the minimap and the menu's hint aren't the map's camera's: they came up with the game's own fade)
            if (blackMask.Armed && reservedFrames == 0 && !SnesEventPrHost.ScreenBlack) SnesEventPrHost.Blacken();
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
            blackAt = UnityEngine.Time.realtimeSinceStartup;
            if (!SnesEventRunner.Package.Events.TryGetValue(s.Event, out var addr))
            {
                State = $"New Game: the package has no event {s.Event}";
                Kit.Warn("[snesev] start: " + State);
                ClearBlackMask();
                return;
            }
            var r = SnesEventRunner.Run(addr, s.SnesMap);
            if (r.StartsWith("event ", StringComparison.Ordinal))
            {
                SnesEventRunner.Host.OpeningMap = s;
                if (blackMask.Armed) SnesEventRunner.Host.StartBlack(SnesEventRunner.Vm);
            }
            else ClearBlackMask();
            string config = "";
            if (CombatRules.PortSetting("battle_speed") is { ValueKind: JsonValueKind.Number } speed)
                config = "; " + NewGameConfig.Apply(speed.GetInt32(), -1, null, null);   // the port's own for a new game
            State = $"New Game on map {f.MapId}: start event {s.Event}: {r}{dropped}{config}";
            Kit.Info("[snesev] start: " + State);
        }
    }
}
