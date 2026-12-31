using System;
using System.Collections.Generic;
using System.Linq;
using Last.Interpreter;
using Last.Management;
using UnityEngine;

namespace PrKit.Events
{
    // The pictures of an SNES event the game's code draws (a "cinematic" command: an airship's flight, a castle that burns)
    // as the remaster shows them: scripts of its own on maps of their own (SnesEventPackage.Ops.Scenes, the porter's cuts of
    // them: no story flag, no item, no song in them). The event stands still while they play. Its room is loaded again when
    // the next command needs it; often the event goes to another room next, and what comes in between (a song, a fade, the
    // party hidden) is only noted. The party, and everyone an event moved, is back where it stood then.
    //
    // Game thread only.
    public sealed partial class SnesEventPrHost
    {
        // the room of the event while the field shows a scene's map
        sealed class Offstage
        {
            public (int PrMap, int Point, int SnesMap) Room;
            public SnesEventInstr Warp;                 // the warp that goes there, not carried out yet (null: the party was there)
            public (int X, int Y)? Cell;                // where the party stood
            public int Facing = -1;                     // the way it faces, or was turned meanwhile
            public readonly Dictionary<int, (int X, int Y, int Facing)> People = new Dictionary<int, (int, int, int)>();
        }
        Offstage away;
        bool black;                                     // the picture is black while `away` (the VM's own Dark is the event's)
        const int StartTries = 120;                     // frames a scene's script may take to start once its map is there
        const double SceneFade = 0.5;

        bool IsBlack(SnesEventVm vm) => away != null ? black : curtain.Down || vm.Dark;

        void Picture(bool lit) => script.Add(lit ? "FadeIn" : "FadeOut", new object[] { 0, 0, 0, 255 }, r: new[] { SceneFade });

        // a command the scene before it shows, or one of the room nobody sees now: noted, nothing plays
        bool Unseen(SnesEventVm vm, SnesEventInstr ins)
        {
            if (ins.Prim == "actor" && OwnRow(vm, ins)?.Skip == true) return true;
            if (away == null) return false;
            switch (ins.Prim)
            {
                case "fade": case "fade_wait": case "mosaic": case "flash": return true;
                case "shake":
                    if (!ins.Args.ContainsKey("frames")) shaking = ins.Args.ContainsKey("mode") ? (ins.Arg("mode") & 3) != 0 : !shaking;
                    return true;
                case "actor":
                    foreach (var a in ins.Actions ?? Array.Empty<SnesEventAction>())
                        if (a.Name.StartsWith("face_", StringComparison.Ordinal)) away.Facing = Array.IndexOf(vm.Dialect.Dirs, a.Name.Substring(5));
                    return true;
                default: return false;
            }
        }

        // the commands that need the event's room on the field
        static bool NeedsRoom(SnesEventVm vm, SnesEventInstr ins, SnesEventPackage.Ops row)
        {
            switch (ins.Prim)
            {
                case "message": case "ask": case "offer": case "choice": case "item_ask": case "naming": case "shop": case "battle":
                case "actor_show": case "actor_hide": case "party_pos": case "object_pos": case "open_door": case "party_look": return true;
                case "actor":
                    // (turned, hidden and shown: noted)
                    return row?.Skip != true && !(vm.Dialect.IsParty(ins.Object) && (ins.Actions ?? Array.Empty<SnesEventAction>())
                        .All(a => a.Name is "show" or "hide" or "toggle" || a.Name.StartsWith("face_", StringComparison.Ordinal)));
                case "unsupported": return row != null && row.Scenes.Count == 0 && row.Main.Count > 0;
                default: return false;
            }
        }

        public SnesEventWait Before(SnesEventVm vm, SnesEventInstr ins) =>
            away != null && NeedsRoom(vm, ins, OwnRow(vm, ins)) ? Back(vm) : null;

        public SnesEventWait Scene(SnesEventVm vm, SnesEventInstr ins) =>
            OwnRow(vm, ins) is { } row && row.Scenes.Count > 0 ? Play(vm, ins, row) : null;

        // a warp to a room that is only seen after the next scene
        void Later(SnesEventVm vm, SnesEventInstr ins, (int PrMap, int Point, int SnesMap) to)
        {
            black = IsBlack(vm);
            away = new Offstage { Room = to, Warp = ins };
        }

        // the room the event is in, and who stands where
        Offstage Here(SnesEventVm vm)
        {
            int map = FieldMaps.Active?.MapId ?? MapScripts.MapId;
            var here = new Offstage
            {
                Room = (map, vm.Package.SceneBack.TryGetValue(map, out int point) ? point : 1, vm.SnesMap),
                Cell = SnesEventRunner.PlayerCell(), Facing = Quantity(vm, "facing") ?? -1,
            };
            foreach (var (id, at) in People()) here.People[id] = at;      // (as the event shows them)
            return here;
        }

        // the people on the field now: their cell, and the way they face
        static IEnumerable<(int Id, (int X, int Y, int Facing) At)> People()
        {
            var fc = FieldMaps.Controller;
            if (fc?.entityList == null) yield break;
            foreach (var e in fc.entityList)
            {
                var p = e?.Property;
                if (p == null || p.EntityId <= 0 || (int)p.ObjectType != Person || e.gameObject == null || !e.gameObject.activeInHierarchy) continue;
                var (x, y) = SnesEventRunner.CellOf(fc, e.transform.position);
                var v = e.GetNormalizedDirectionVector();
                yield return (p.EntityId, (x, y, Mathf.Abs(v.x) > Mathf.Abs(v.y) ? v.x > 0 ? 1 : 3 : v.y >= 0 ? 0 : 2));
            }
        }
        const int Person = 6;       // a PR map object's type: an NPC

        // a command's scenes, one after the other, then its other ops (a warp's own come with the arrival)
        SnesEventWait Play(SnesEventVm vm, SnesEventInstr ins, SnesEventPackage.Ops row)
        {
            int part = 0, loaded = -1, tries = 0, from = 0;
            bool ready = false, runs = false;
            string riding = "0";
            SnesEventWait go = null, w = null;
            w = new SnesEventWait(() =>
            {
                Pump();
                if (go != null)
                {
                    if (!go.Poll()) return false;
                    go = null;
                }
                if (!Idle) return false;
                HoldEventState();
                if (!ready)
                {
                    ready = true;
                    riding = (Quantity(vm, "riding") ?? 0).ToString();
                    if (row.Scenes.Exists(s => s.Map >= 0))
                    {
                        bool was = IsBlack(vm);
                        away ??= Here(vm);
                        black = true;
                        if (!was) { Picture(false); return false; }
                    }
                }
                if (runs)
                {
                    if (Time.frameCount - from < 3 || MapScripts.Busy) return false;
                    runs = false; part++; tries = 0;
                    Aim(false);
                }
                if (part < row.Scenes.Count)
                {
                    var s = row.Scenes[part];
                    string name = s.Script.Replace("{riding}", riding);
                    if (name.Contains("{y}")) name = name.Replace("{y}", (SnesEventRunner.PlayerCell()?.Y ?? 0).ToString());
                    if (s.Map >= 0 && loaded != part)
                    {
                        loaded = part;
                        go = ToMap(vm, (s.Map, s.Point, -1), $"the scene {name}", true, () => SnesRoomSong.Entered(-1, true), s.View);
                        return false;
                    }
                    if (s.Map < 0 && curtain.Down) { Open(); return false; }     // (played in the event's room: that is seen first)
                    curtain.Lift();                                             // (a scene of the game's own fades in by itself)
                    Aim(true);
                    string why = MapScripts.Start(name);
                    if (why != null)
                    {
                        Aim(false);
                        if (++tries < StartTries) return false;
                        Log?.Invoke($"scene: {why}");
                        part++; tries = 0;
                        return false;
                    }
                    vm.Trace.Add("scene", name);
                    runs = true; from = Time.frameCount;
                    return false;
                }
                if (row.Scenes[^1].Lands is var lands && lands >= 0) { Landed(vm, lands); w.Value = 1; }
                else if (away != null) black = !row.Lit;
                if (ins.Prim != "warp" && (row.Main.Count > 0 || row.Blocks.Count > 0)) Raw(vm, row, $"SNES {ins.Name} {ins.Addr:X6}");
                Write(vm, row.Bits);
                return true;
            });
            return w;
        }

        // the scene's own script left the party on the field, the picture on
        void Landed(SnesEventVm vm, int snesMap)
        {
            int map = FieldMaps.Active?.MapId ?? MapScripts.MapId;
            away = null;
            SnesEventRouter.Offstage = false;
            vm.Moved(snesMap);
            Room = vm.Package.ByPrMap(map, snesMap)?.Pr;
            SnesEventRouter.Arrived(map, snesMap);
            SnesEventRouter.Settle();
            SnesRoomSong.Entered(snesMap, true);
            Landing = Room != null && SnesEventRunner.PlayerCell() is { } cell ? (snesMap, Room.SnesCell(cell.X, cell.Y).X, Room.SnesCell(cell.X, cell.Y).Y, cell) : null;
            if (shaking) script.Add("Shake", new object[] { 1, 1 });
        }

        // the party is in a room of the event's again after a scene: the picture is as the event has it
        void Onstage(SnesEventVm vm)
        {
            if (away == null) return;
            away = null;
            SnesEventRouter.Offstage = false;
            if (vm.Dialect.RoomsOpenBlack) return;                              // (behind the curtain)
            if (black != vm.Dark) Picture(!vm.Dark);
        }

        // the event's room again: by the warp that waits, else where the party was
        SnesEventWait Back(SnesEventVm vm)
        {
            var at = away;
            SnesEventWait go = null;
            return new SnesEventWait(() =>
            {
                if (go == null)
                {
                    Pump();
                    if (!Idle) return false;
                    go = ToMap(vm, at.Room, "the scene is over: back", true, () =>
                    {
                        SnesEventRouter.Offstage = false;
                        if (at.Warp != null) Arrive(vm, at.Warp, at.Room); else Restore(vm, at);
                        var ops = new List<PrScriptBuilder.Op>();
                        if (at.Cell is { } cell) ops.Add(PrScriptBuilder.Make("SetPos", new object[] { cell.X, cell.Y }));
                        if (at.Facing >= 0) ops.Add(PrScriptBuilder.Make("LookAt", new object[] { at.Facing }));
                        if (vm.PartyHidden) ops.Add(PrScriptBuilder.Make("Hide"));
                        script.Puppet(-1001, ops, true, "the party after the scene");
                        Onstage(vm);
                    });
                }
                return go.Poll();
            });
        }

        // the room as the event left it: everyone it moved, turned, showed or hid
        void Restore(SnesEventVm vm, Offstage at)
        {
            Room = vm.Package.ByPrMap(at.Room.PrMap, at.Room.SnesMap)?.Pr;
            SnesEventRouter.Arrived(at.Room.PrMap, at.Room.SnesMap);
            SnesEventRouter.Settle();
            SnesRoomSong.Entered(at.Room.SnesMap, true);
            if (shaking) script.Add("Shake", new object[] { 1, 1 });
            var here = People().ToDictionary(p => p.Id, p => p.At);
            var all = FieldMaps.Controller?.entityList;
            if (all != null)
                foreach (var e in all)
                {
                    if (e?.Property is not { } prop || prop.EntityId <= 0 || (int)prop.ObjectType != Person || e.gameObject == null) continue;
                    bool was = at.People.ContainsKey(prop.EntityId), now = here.ContainsKey(prop.EntityId);
                    if (was == now) continue;
                    SnesEventRouter.Brought(prop.EntityId, was);
                    if (was) e.Show(0f); else e.Hide(0f);
                }
            foreach (var (id, now) in People().ToList())
                if (at.People.TryGetValue(id, out var was) && was != now)
                    script.Puppet(id, new List<PrScriptBuilder.Op> { PrScriptBuilder.Make("SetPos", new object[] { was.X, was.Y }),
                                                                     PrScriptBuilder.Make("LookAt", new object[] { was.Facing }) }, true, "back where the event left it");
        }
    }
}
