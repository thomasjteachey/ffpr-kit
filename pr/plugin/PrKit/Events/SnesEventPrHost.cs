using System;
using System.Collections.Generic;
using System.Linq;
using Last.Interpreter;
using Last.Battle;
using Last.Management;
using Last.Map;
using UnityEngine;
using Object = UnityEngine.Object;

namespace PrKit.Events
{
    // The event VM's host on the Pixel Remaster (FF IV, V and VI alike: Last.* only). Primitives become the PR's own
    // script instructions (PrScriptBuilder) and the game's interpreter plays them; story state (event bits, words)
    // stays in the VM. Instructions gather while the VM runs and are played at a sync point: a choice (its answer
    // is read back from the interpreter), a battle (started as EncountBoss once the script before it has played),
    // and the end of the event. Each game's numbers come from the package (dialogue keys, items, songs, sounds,
    // monster parties, a map's actors) and the dialect (which objects are characters, party slots, the camera).
    public sealed class SnesEventPrHost : ISnesEventHost, ISnesEventMirror, ISnesEventQuantities
    {
        public SnesEventPackage.PrRoom Room;                 // the PR room the event runs in (its actors), when known
        const string ScriptName = "snes_event_vm";
        readonly PrScriptBuilder script = new PrScriptBuilder(ScriptName);
        readonly Dictionary<int, SnesEventPackage.Ops> afterWarp = new Dictionary<int, SnesEventPackage.Ops>();
        readonly Dictionary<int, List<PrScriptBuilder.Op>> idle = new Dictionary<int, List<PrScriptBuilder.Op>>();
        bool playing, startedInPlayer;
        int playedFrame;
        public int Scripts { get; private set; }            // scripts played so far
        public string LastScript = "";                       // the last script's ops (Dump), for the trace
        public bool TestBattles;                             // test runs: monsters at 1 HP and auto battle, so a scene goes on
        public bool PositionMarks;                           // test runs: where everyone stands after each waited object queue
        public readonly SortedSet<string> Missing = new SortedSet<string>();   // primitives this host doesn't do yet
        public Action<string> Log;
        string battleError;

        // nothing gathered and nothing playing
        public bool Idle => !playing && script.Empty;
        // the mod's last event handed over to the remaster's own ending (its credits): the game is won
        public static event Action EndingBegan;
        // why a gathered PR script hasn't started (status lines)
        public string Held => playing || script.Empty ? null
            : Integrator.Instance == null ? "a PR script waits: no interpreter on this scene"
            : MapScripts.Busy ? "a PR script waits: the interpreter is busy (" + InterpreterCores.Describe(true) + ")" : null;
        // how long the PR script now playing has played (0: none)
        public int PlayingFrames => playing ? Time.frameCount - playedFrame : 0;

        // each frame: play what gathered once the interpreter is free; see when it is done
        public void Pump()
        {
            var integ = Integrator.Instance;
            if (playing)
            {
                if (Time.frameCount - playedFrame < 2 || MapScripts.MainCoreAlive(integ)) return;
                playing = false;
                if (startedInPlayer) FieldMaps.EndEventState();
            }
            if (script.Empty || integ == null || MapScripts.Busy) return;
            string json;
            try { json = script.ToJson(); }
            catch (Exception e) { Log?.Invoke($"error building the PR script: {e.Message}"); script.Clear(); return; }
            LastScript = script.Dump();
            script.Clear();
            Scripts++;
            Log?.Invoke($"pr script {Scripts}: {LastScript}");
            ICallbacks cb = null;
            try { cb = new Last.Battle.EventCallBacks().Cast<ICallbacks>(); }
            catch (Exception) { }
            startedInPlayer = FieldMaps.MainGameState == SubSceneManagerMainGame.State.Player;
            integ.SetScriptName($"{ScriptName}_{Scripts}");
            integ.Execute(json, cb, true);
            playing = true;
            playedFrame = Time.frameCount;
        }

        public void Reset()
        {
            script.Clear();
            OpeningMap = null;
            afterWarp.Clear();
            Landing = null;
            playing = false;
            battleError = null;
            nameKept = null;
        }

        // the script it plays, ended with the game it belongs to: the interpreter outlives the title screen, and the rest of
        // the script would run in the next game (a fade, a window, a system call that finds no field)
        public string EndScript() =>
            playing && MapScripts.Current?.StartsWith(ScriptName + "_", StringComparison.Ordinal) == true ? InterpreterCores.EndAll() : null;

        // --- primitives ---------------------------------------------------------------------------------------

        public SnesEventWait Run(SnesEventVm vm, SnesEventInstr ins)
        {
            var p = vm.Package;
            string n = ins.Name;
            switch (ins.Prim)
            {
                case "message":
                    {
                        int dlg = ins.Arg("dlg") & vm.Dialect.DialogMask;
                        p.Dialog.TryGetValue(dlg, out var line);
                        var keys = (line?.Keys?.Length > 0 ? line.Keys : new[] { line?.Key })
                            .Where(key => !string.IsNullOrEmpty(key) && GameText.Has(key)).ToArray();
                        if (keys.Length == 0)
                        {
                            // An authored empty line with no choice is deliberate: nothing to show.
                            if (line?.Text == "" && line.Choices == 0) return null;
                            // No PR line: the SNES text itself (or a placeholder) under a key of the VM's own, so the
                            // player still reads something and a choice after it still gets asked.
                            if (string.IsNullOrEmpty(line?.Text))
                                vm.Trace.Add("missing_dialogue", $"line {dlg} on SNES map {vm.SnesMap} at {ins.Addr:X6}");
                            string key = $"SNESEV_DLG_{dlg:D4}";
                            GameText.Set(key, string.IsNullOrEmpty(line?.Text) ? $"(SNES dialogue {dlg})" : line.Text);
                            keys = new[] { key };
                        }
                        foreach (var key in keys)
                        {
                            script.Add("Msg", s: new[] { key }, comment: $"SNES dialogue {dlg}");
                            string shown = GameText.Get(key) ?? "";
                            vm.Trace.Add("msg", $"{key}={(shown.Length > 40 ? shown.Substring(0, 40) : shown)}");
                        }
                        if (line?.ChoiceKeys?.Length > 0)
                        {
                            if (!line.ChoiceKeys.All(key => !string.IsNullOrEmpty(key) && GameText.Has(key)))
                                vm.Trace.Add("missing_dialogue", $"a choice of line {dlg} on SNES map {vm.SnesMap} at {ins.Addr:X6}");
                            script.Add("Select", s: line.ChoiceKeys);
                        }
                        // a PR whose choice menu isn't part of the line (a yes/no window): Select with no keys
                        else if (line?.ChoiceKeys != null && line.Choices > 0) script.Add("Select");
                        return null;
                    }
                case "message_close": script.Add("MsgClose"); return null;
                case "message_wait": return null;
                case "choice":
                    {
                        SnesEventWait w = null;
                        w = new SnesEventWait(() =>
                        {
                            Pump();
                            if (!Idle) return false;
                            w.Value = DataStorage.Instance?.GetMessageSelection() ?? 0;
                            return true;
                        });
                        return w;
                    }
                case "actor":
                    Actor(vm, ins);
                    if (ins.Wait) Mark(ins);
                    return null;
                case "actor_wait": script.Add("FinishPuppet"); Mark(ins); return null;
                case "actor_show":
                case "actor_hide":
                    {
                        int e = Entity(vm, ins.Arg("obj"));
                        if (e == NoEntity || !OnField(e)) return null;
                        SnesEventRouter.SentOff(e, ins.Prim == "actor_hide");
                        script.Puppet(e, new List<PrScriptBuilder.Op> { PrScriptBuilder.Make(ins.Prim == "actor_show" ? "Show" : "Hide") }, true);
                        return null;
                    }
                case "wait":
                    {
                        // the command's own count, else the one its name says (wait_15 ...)
                        int frames = ins.Args.TryGetValue("frames", out var f) ? f
                            : ins.Args.TryGetValue("quarters", out var q) ? q * 15
                            : n.StartsWith("wait_") && int.TryParse(n.Substring(5), out var named) ? named : 0;
                        script.Add("Wait", r: new[] { Math.Round(frames / vm.Dialect.FrameRate, 3) });
                        return null;
                    }
                case "fade":
                    {
                        bool fadeIn = n.Contains("in");
                        double secs = ins.Args.ContainsKey("speed") ? Math.Round(Math.Min(2.0, Math.Max(0.2, 256.0 / Math.Max(ins.Arg("speed"), 1) / 60)), 2) : 0.7;
                        script.Add(fadeIn ? "FadeIn" : "FadeOut", new object[] { 0, 0, 0, 255 }, r: new[] { secs });
                        return null;
                    }
                case "fade_wait": return null;
                case "item":
                    {
                        if (!p.Items.TryGetValue(ins.Arg("item"), out var cid)) { Note("item " + ins.Arg("item") + " (no PR item)"); return null; }
                        script.Add(n.EndsWith("remove") ? "RemoveItem" : "GetItem", new object[] { cid, 1 }, comment: $"SNES item {ins.Arg("item")}");
                        return null;
                    }
                case "gil":
                    {
                        // at its place in the scene: what gathered plays first
                        int amount = ins.Arg("gil");
                        bool add = !n.EndsWith("remove");
                        return SyncThen(() =>
                        {
                            var c = new OwnedItemClient();
                            if (add) c.AddGil(amount); else c.RemoveGil(amount);
                        });
                    }
                case "song":
                    {
                        int song = ins.Arg("song");
                        if (n == "song") song &= 0x7F;
                        // the package's PR id of the song; 0, or a song 0 the package doesn't have, is silence
                        if (!p.Songs.TryGetValue(song, out var bgm) && song != 0) { Note($"song {song} (no PR song)"); return null; }
                        int before = SnesRoomSong.Asked(bgm, p.Ambience.TryGetValue(song, out var place) ? place : 0);
                        if (place > 0) script.Add("PlayEnvSe", new object[] { place, 1 }, comment: $"SNES song {song}");
                        else if (before > 0) script.Add("StopEnvSe");
                        if (bgm <= 0) script.Add("StopBGM", r: new[] { 0.0 }, comment: $"SNES song {song}");
                        else script.Add("PlayBGM", new object[] { bgm, 1 }, r: new[] { ins.Arg("fade_frames") / vm.Dialect.FrameRate }, comment: $"SNES song {song}");
                        return null;
                    }
                case "song_stop": script.Add("StopBGM", r: new[] { 0.7 }); return null;
                case "song_resume": script.Add("ReplayBgm"); return null;
                case "sound_driver":
                    if (!Splice(vm, ins)) { Note(ins.Prim); return null; }
                    if (!p.TryOps(ins.Addr, Room?.Id ?? -1, out var driver) || (driver.BgmFade ?? driver.SeFade) == null) return null;
                    return SyncThen(() =>
                    {
                        if (driver.BgmFade is { } song) FadePlayingBgm(song.Volume, song.Seconds);
                        if (driver.SeFade is { } se) FadePlayingSounds(se.Volume, se.Seconds);
                    });
                case "starting_jobs":
                    if (StartJobs != null && p.TryOps(ins.Addr, Room?.Id ?? -1, out var setup) && setup.StartingJobs.Length > 0)
                    {
                        Splice(vm, ins);
                        return SyncThen(() => StartJobs(setup.StartingJobs, Log));
                    }
                    Note(ins.Prim);
                    return null;
                case "sound":
                    if (SnesEventRouter.ShowsRoomChange) return null;
                    if (p.Sounds.TryGetValue(ins.Arg("sound"), out var se)) script.Add("PlaySE", new object[] { se, 1 }, comment: $"SNES sound {ins.Arg("sound"):X2}");
                    else Note($"sound {ins.Arg("sound"):X2} (no PR sound)");
                    return null;
                case "restore":
                    if (n == "hp_restore") script.Add("RecoveryHP", new object[] { 9999, 1, 1 });
                    else if (n == "mp_restore") script.Add("RecoveryMP", new object[] { 9999, 1, 1, 1 });
                    else if (ins.Op?.Full >= 0 && ins.Arg("amount") == ins.Op.Full)
                    {
                        // one character's
                        var whose = Characters(ins);
                        return SyncThen(() => PartyState.Refill(whose, mp: n.StartsWith("mp")));
                    }
                    else if (!Splice(vm, ins)) Note(n);
                    return null;
                case "status":
                    {
                        // a mask of one character's statuses: those left clear are cured (remove), those set given (set)
                        if (ins.Op == null || ins.Op.Statuses.Length == 0 || n.EndsWith("toggle")) goto default;
                        int mask = ins.Arg("status");
                        bool cure = n.EndsWith("remove");
                        foreach (int who in Characters(ins).Where(PartyState.InParty))
                            for (int b = 0; b < ins.Op.Statuses.Length; b++)
                                if (ins.Op.Statuses[b] != 0 && ((mask >> b & 1) != 0) != cure)
                                    script.Add(cure ? "RemoveCondition" : "AddCondition", new object[] { ins.Op.Statuses[b], who });
                        return null;
                    }
                case "name_check":
                    if (!p.TryOps(ins.Addr, Room?.Id ?? -1, out var check) || check.Name is not { } wanted) { Note(ins.Prim); return null; }
                    return SyncThen(() =>
                    {
                        if (nameKept == null) { nameKept = PartyState.Name(wanted.Character) ?? ""; return; }
                        bool same = PartyState.Name(wanted.Character) == wanted.Text;
                        vm.Trace.Add("name", same ? "the one asked for" : "another");
                        if (same) Write(vm, check.Bits);
                        PartyState.Rename(wanted.Character, nameKept);
                        nameKept = null;
                    });
                case "shake":
                    if (SnesEventRouter.ShowsRoomChange) return null;
                    script.Add("Shake", new object[] { (ins.Arg("mode") & 3) != 0 ? 1 : 0, 1 }); return null;
                case "flash": script.Add("Flash", new object[] { 255, 255, 255, 255 }, r: new[] { 0.2 }); return null;
                case "actor_event":
                    // an object's talk event changes until the room loads again (the SNES keeps it in the map's RAM copy):
                    // the router runs the new event when that object is talked to
                    SnesEventRouter.SetEvent(vm.SnesMap, ins.Arg("obj"), ins.Arg("event"));
                    vm.Trace.Add("actor", $"event {ins.Arg("obj"):X2} -> {ins.Arg("event"):X6}");
                    return null;
                case "party_pos":
                    {
                        // the party to an SNES cell of the room: the leader's SetPos at that cell plus the room's offset
                        if (Room == null) { Note("party_pos (no PR room)"); return null; }
                        var to = Room.Cell(ins.Arg("x"), ins.Arg("y"));
                        PlaceParty(to.X, to.Y);
                        return null;
                    }
                case "object_pos":
                    {
                        // an object to an SNES cell of the room (the room's offset added), or with "rel" to a step from the
                        // player's own cell; "dir" (when the command has one) the way it then faces
                        int obj = ins.Arg("obj"), e = Entity(vm, obj);
                        if (e == NoEntity || !OnField(e)) return null;
                        int x = ins.Arg("x"), y = ins.Arg("y");
                        if (ins.Args.ContainsKey("rel"))
                        {
                            var pc = SnesEventRunner.PlayerCell();
                            if (pc == null) { Note("object_pos (no player)"); return null; }
                            x += pc.Value.X; y += pc.Value.Y;
                        }
                        else if (Room == null) { Note("object_pos (no PR room)"); return null; }
                        else (x, y) = Room.Cell(x, y);
                        vm.Trace.Add("pos", $"e{e}@{x},{y}");
                        var body = new List<PrScriptBuilder.Op> { PrScriptBuilder.Make("SetPos", new object[] { x, y }) };
                        if (ins.Args.TryGetValue("dir", out var dir)) body.Add(PrScriptBuilder.Make("LookAt", new object[] { dir }));
                        script.Puppet(e, body, true, $"SNES object {obj:X2} to ({ins.Arg("x")},{ins.Arg("y")}){(ins.Args.ContainsKey("rel") ? " from the player" : "")}");
                        return null;
                    }
                case "battle": return Battle(vm, ins);
                case "warp": return Warp(vm, ins);
                default:
                    // party, shop, tiles, tints, naming, party menu ...: the package's PR ops for this command (the porter's
                    // translation), else nothing yet
                    if (!Splice(vm, ins)) Note(ins.Prim);
                    return null;
            }
        }

        // the package's PR ops for this command, if it has some
        bool Splice(SnesEventVm vm, SnesEventInstr ins)
        {
            if (!vm.Package.TryOps(ins.Addr, Room?.Id ?? -1, out var ops)) return false;
            foreach (var (bit, set) in ops.When)
                if (vm.State.Bit(bit) != set) { vm.Trace.Add("when", $"{ins.Name} {ins.Addr:X6}: {bit:X3} isn't {(set ? "set" : "clear")}"); return true; }
            if (ops.AfterWarp >= 0) afterWarp[ops.AfterWarp] = ops;
            else if (ops.Main.Count > 0 || ops.Blocks.Count > 0)
                script.AddRaw(ops.Main, ops.Blocks, $"SNES {ins.Name} {ins.Addr:X6}");
            Write(vm, ops.Bits);
            if (ops.Ends)
            {
                Landing = null;
                vm.Stop("the remaster's own script goes on");
                try { EndingBegan?.Invoke(); }
                catch (Exception e) { Hooks.WarnOnce("ending-began", e); }
            }
            return true;
        }

        // the PR characters a command's own character number stands for
        static int[] Characters(SnesEventInstr ins)
        {
            int k = ins.Arg("char");
            return ins.Op != null && k >= 0 && k < ins.Op.Characters.Length ? ins.Op.Characters[k] : Array.Empty<int>();
        }

        static void Write(SnesEventVm vm, List<(int Bit, bool On)> bits)
        {
            foreach (var (bit, on) in bits)
                if (vm.State.SetBit(bit, on)) vm.Trace.Add("bit", (on ? "+" : "-") + bit.ToString("X3"));
        }

        string nameKept;        // name_check: the name kept aside (null: none)

        // where the event's last warp put the party: the SNES map and cell it names, and the cell of the PR room
        public (int SnesMap, int X, int Y, (int X, int Y) Cell)? Landing { get; private set; }

        void Arrive(SnesEventVm vm, SnesEventInstr ins, (int PrMap, int Point, int SnesMap) warp)
        {
            Room = vm.Package.ByPrMap(warp.PrMap, warp.SnesMap)?.Pr;
            SnesEventRouter.Arrived(warp.PrMap, warp.SnesMap);
            SnesEventRouter.Settle();
            Landing = SnesEventRunner.PlayerCell() is { } cell ? (warp.SnesMap, ins.Arg("x"), ins.Arg("y"), cell) : null;
            SnesRoomSong.Entered(warp.SnesMap, true);
            // the warp's own ops (the vehicle it says the party arrives on), then those another command keeps for the arrival
            if (vm.Package.TryOps(ins.Addr, -1, out var own)) script.AddRaw(own.Main, own.Blocks, $"SNES {ins.Name} {ins.Addr:X6}");
            if (afterWarp.Remove(ins.Addr, out var ops))
                script.AddRaw(ops.Main, ops.Blocks, $"SNES arrival {ins.Addr:X6}");
        }

        // story state the VM keeps that the PR's own systems read too: a learned flag tie, a character joining or leaving,
        // an event word the PR keeps (the package's ops); an NPC's show bit shows or hides its actor in this room
        public bool Mirror(SnesEventVm vm, SnesEventInstr ins)
        {
            bool done = Splice(vm, ins);
            if (ins.Prim == "event_bit" && Room != null && vm.SnesMap >= 0 && vm.Package.Maps.TryGetValue(vm.SnesMap, out var m))
            {
                int bit = ins.Arg("bit");
                bool on = !ins.Name.EndsWith("clear", StringComparison.Ordinal);
                foreach (var npc in m.Npcs)
                {
                    if (npc.ShowBit != bit || !Room.Entities.TryGetValue(vm.Dialect.NpcFirst + npc.Index, out var e) || !OnField(e)) continue;
                    if (!SnesEventRouter.Stage(e, on)) continue;        // (not there: nothing to hide)
                    SnesEventRouter.SentOff(e, !on);
                    script.Puppet(e, new List<PrScriptBuilder.Op> { PrScriptBuilder.Make(on ? "Show" : "Hide") }, true, $"SNES NPC {npc.Index} show bit {bit:X3}");
                    done = true;
                }
            }
            return done;
        }

        void PlaceParty(int x, int y) =>
            script.Puppet(-1001, new List<PrScriptBuilder.Op> { PrScriptBuilder.Make("SetPos", new object[] { x, y }) },
                true, $"SNES party to ({x},{y})");

        internal SnesEventPackage.StartInfo OpeningMap;

        // a warp: what gathered plays, then the PR map change (the package's arrival: map and point); the event goes on
        // once the new room is on the field and its own load script is done
        SnesEventWait Warp(SnesEventVm vm, SnesEventInstr ins)
        {
            if (!vm.Package.TryWarp(ins.Addr, vm.SnesMap, out var w)) { Note($"warp to SNES map {ins.Arg("map")} (no PR arrival)"); return null; }
            if (OpeningMap is { } opening && opening.Warp == ins.Addr && opening.Map == w.PrMap && opening.Point == w.Point &&
                opening.SnesMap == w.SnesMap && FieldMaps.Active?.MapId == w.PrMap)
            {
                OpeningMap = null;
                Arrive(vm, ins, w);
                Log?.Invoke($"warp: SNES map {w.SnesMap} -> PR map {w.PrMap} point {w.Point} (already on the opening map)");
                return null;
            }
            int stage = 0, frame = 0, from = -1;
            bool off = false;
            return new SnesEventWait(() =>
            {
                frame++;
                switch (stage)
                {
                    case 0:
                        Pump();
                        if (!Idle) return false;
                        // off what the party rides first, as the remaster's own scenes do before a map change
                        if (!off && Quantity(vm, "riding") is int ridden && ridden > 0 && vm.Package.RideOff.TryGetValue(ridden, out var down))
                        {
                            off = true;
                            script.AddRaw(down.Main, down.Blocks, $"SNES {ins.Name} {ins.Addr:X6}: off vehicle {ridden}");
                            return false;
                        }
                        var ep = Object.FindObjectOfType<MainGame>()?.eventProcedure;
                        if (ep == null) return frame > 600;
                        from = FieldMaps.Active?.Revision ?? -1;
                        var ld = new LoadData();
                        ld.NextMapData(w.PrMap, w.Point, ViewType.Normal);
                        SnesRoomSong.Leaving(w.SnesMap);
                        if (ins.Arg("parent") == 0) WorldReturn.Keep();
                        ep.EventGotoMap(ld, false, false);
                        Log?.Invoke($"warp: SNES map {w.SnesMap} -> PR map {w.PrMap} point {w.Point}");
                        stage = 1; frame = 0;
                        return false;
                    default:
                        var now = FieldMaps.Active;
                        bool there = now != null && now.Value.MapId == w.PrMap && now.Value.Revision != from;
                        if (!there || MapScripts.Busy) return frame > 1800;
                        Arrive(vm, ins, w);
                        return true;
                }
            });
        }

        // test runs: a SysCall that records where everyone stands once the script gets past it (SnesEventRunner.Positions),
        // tagged with the SNES address the event goes on at, as the SNES comparison tags its own
        void Mark(SnesEventInstr ins)
        {
            if (PositionMarks) script.Add("SysCall", s: new[] { $"{SnesEventRunner.PositionMark} {ins.Addr + ins.Size:X6}" });
        }

        void Note(string what)
        {
            if (Missing.Add(what)) Log?.Invoke("missing primitive: " + what);
        }

        // A scene fades the current track, while the player's BGM category setting stays independent.
        void FadePlayingBgm(float volume, float seconds)
        {
            var audio = AudioManager.Instance;
            var channels = audio?.bgmChannel?.channels;
            if (channels == null) return;
            for (int i = 0; i < channels.Length; i++)
                if (audio.IsPlaying(audio.bgmChannel, i)) channels[i]?.SetVolume(volume, seconds);
            Log?.Invoke($"scene BGM volume {volume:P0} over {seconds:0.00} s");
        }

        // The sounds that play now (a script's StopSE only knows the last one that script started). The next sound is at
        // full volume again, as on the SNES.
        void FadePlayingSounds(float volume, float seconds)
        {
            var audio = AudioManager.Instance;
            var playing = audio?.seChannel?.instances;
            if (playing == null) return;
            var ids = new List<int>();
            foreach (var kv in playing) ids.Add(kv.Key);
            foreach (int id in ids)
                if (volume <= 0) audio.Stop(id, seconds);
                else audio.SetVolumeSe(id, volume, seconds);
            Log?.Invoke($"scene sounds ({ids.Count}) volume {volume:P0} over {seconds:0.00} s");
        }

        // a wait that plays what gathered, then does `then` once the interpreter is free
        SnesEventWait SyncThen(Action then)
        {
            bool done = false;
            return new SnesEventWait(() =>
            {
                if (done) return true;
                Pump();
                if (!Idle) return false;
                try { then(); }
                catch (Exception e) { Log?.Invoke($"error: {e.Message}"); }
                done = true;
                return true;
            });
        }

        const int NoEntity = int.MinValue;

        // a room's own entity (a positive PR entity id) is on the field only on the story layer its load script shows: a
        // puppet for one that isn't there would hold the script for good. The scripts' own ids for characters and party
        // slots (negative) are always there.
        bool OnField(int e)
        {
            if (e < 0) return true;
            var ids = SnesEventRouter.OnField();
            if (ids == null || ids.Contains(e)) return true;
            Note($"entity {e} not on the field (another story layer)");
            return false;
        }

        // an SNES object -> the PR entity: characters and party slots by the dialect, a map's NPCs by the package
        int Entity(SnesEventVm vm, int obj)
        {
            var d = vm.Dialect;
            if (Room != null && Room.Entities.TryGetValue(obj, out var re)) return re;
            if (vm.SnesMap >= 0 && vm.Package.Maps.TryGetValue(vm.SnesMap, out var room) && room.Entities.TryGetValue(obj, out var e)) return e;
            if (obj == d.Camera) return NoEntity;
            if (d.IsParty(obj)) return -1001 - (obj - d.PartyFirst);
            if (d.NpcFirst >= 0 && obj < d.NpcFirst)
                return vm.Package.Characters.TryGetValue(obj, out var c) ? -c : -(obj + 1);
            Note($"object {obj:X2} on SNES map {vm.SnesMap} (no PR entity)");
            return NoEntity;
        }

        void Actor(SnesEventVm vm, SnesEventInstr ins)
        {
            int e = Entity(vm, ins.Object);
            if (e == NoEntity || ins.Actions == null || !OnField(e)) return;
            var (dx, dy) = Steps(vm, ins.Actions);
            string seen = Array.FindLast(ins.Actions, a => a.Name == "show" || a.Name == "hide").Name;
            if (seen != null) SnesEventRouter.SentOff(e, seen == "hide");
            if (!SnesEventRouter.Stage(e, ins.Actions.Any(a => a.Name == "show"), dx, dy)) return;
            var body = new List<PrScriptBuilder.Op>();
            foreach (var a in ins.Actions)
            {
                if (a.Name == "move") body.Add(PrScriptBuilder.Make("Move", new object[] { a.Args[0], a.Args[1], -1 }));
                else if (a.Name == "diag" && a.Args.Length > 0 && vm.Dialect.Diagonals.TryGetValue(a.Args[0], out var dg))
                    foreach (var (dir, n) in DiagonalSteps(dg.Dx, dg.Dy)) body.Add(PrScriptBuilder.Make("Move", new object[] { dir, n, -1 }));
                else if (a.Name.StartsWith("face_"))
                {
                    int dir = Array.IndexOf(vm.Dialect.Dirs, a.Name.Substring(5));
                    if (dir >= 0) body.Add(PrScriptBuilder.Make("LookAt", new object[] { dir }));
                }
                else if (a.Name == "wait" && a.Args.Length > 0)
                    body.Add(PrScriptBuilder.Make("Wait", r: new[] { Math.Round(a.Args[0] * 4 / vm.Dialect.FrameRate, 3) }));
                else if (a.Name == "show") body.Add(PrScriptBuilder.Make("Show"));
                else if (a.Name == "hide") body.Add(PrScriptBuilder.Make("Hide"));
                else if (a.Name == "pos" && a.Args.Length >= 2 && Room != null)
                {
                    var to = Room.Cell(a.Args[0], a.Args[1]);
                    body.Add(PrScriptBuilder.Make("SetPos", new object[] { to.X, to.Y }));
                }
                // poses, speeds, jumps: later
            }
            script.Puppet(e, body, ins.Wait, $"SNES object {ins.Object:X2}");
        }

        // how far an object's actions move it
        static (int Dx, int Dy) Steps(SnesEventVm vm, SnesEventAction[] actions)
        {
            int x = 0, y = 0;
            foreach (var a in actions)
                if (a.Name == "move" && a.Args.Length > 1)
                {
                    x += a.Args[0] == 1 ? a.Args[1] : a.Args[0] == 3 ? -a.Args[1] : 0;
                    y += a.Args[0] == 2 ? a.Args[1] : a.Args[0] == 0 ? -a.Args[1] : 0;
                }
                else if (a.Name == "diag" && a.Args.Length > 0 && vm.Dialect.Diagonals.TryGetValue(a.Args[0], out var dg)) { x += dg.Dx; y += dg.Dy; }
            return (x, y);
        }

        // a diagonal as straight steps that keep close to it (the PR walks the four directions: 0 up, 1 right, 2 down,
        // 3 left): the longer way first, then turns; a run of one direction is one step of n cells
        static List<(int Dir, int Cells)> DiagonalSteps(int dx, int dy)
        {
            var steps = new List<(int, int)>();
            bool lastX = false;
            while (dx != 0 || dy != 0)
            {
                int dir;
                if (Math.Abs(dy) > Math.Abs(dx) || (Math.Abs(dy) == Math.Abs(dx) && lastX)) { dir = dy > 0 ? 2 : 0; dy -= Math.Sign(dy); lastX = false; }
                else { dir = dx > 0 ? 1 : 3; dx -= Math.Sign(dx); lastX = true; }
                if (steps.Count > 0 && steps[steps.Count - 1].Item1 == dir) steps[steps.Count - 1] = (dir, steps[steps.Count - 1].Item2 + 1);
                else steps.Add((dir, 1));
            }
            return steps;
        }

        // which of a battle group's two formations, and the VM's random jumps: one generator for the whole game
        public readonly System.Random Rng = new System.Random();

        // --- battle: the scene so far plays, then EncountBoss with the pack's PR monster party; back on the field
        // the wait's Value says lost (1) or won (0) for the VM's battle-lost bit
        SnesEventWait Battle(SnesEventVm vm, SnesEventInstr ins)
        {
            int pack = ins.Arg("pack");
            if (!vm.Package.Packs.TryGetValue(pack, out var pp) || pp.Party <= 0)
            {
                Note($"battle pack {pack} (no PR party)");
                return null;
            }
            int party = pp.Choose(Rng);
            int stage = 0, frame = 0;
            bool lost = false;
            SnesEventWait w = null;
            w = new SnesEventWait(() =>
            {
                frame++;
                switch (stage)
                {
                    case 0:
                        Pump();
                        if (!Idle || MapScripts.Busy) return false;
                        var r = Harness.StartBattle(party);
                        if (r.StartsWith("error")) { battleError = r; Log?.Invoke($"battle {party}: {r}"); return frame > 600; }
                        Log?.Invoke($"battle: pack {pack} -> PR party {party}: {r}");
                        stage = 1; frame = 0;
                        return false;
                    case 1:
                        if (Harness.InBattle) { stage = 2; frame = 0; }
                        else if (frame > 1800) { Log?.Invoke($"battle {party} didn't start"); return true; }
                        return false;
                    case 2:
                        if (Harness.InBattle)
                        {
                            try
                            {
                                var end = BattlePlugManager.Instance()?.BattleEndJugment?.GetEndJugment().ToString();
                                if (end == "Lose") lost = true;
                            }
                            catch (Exception) { }
                            if (TestBattles && frame % 30 == 1) Harness.TestBattleTurn();
                            return false;
                        }
                        stage = 3; frame = 0;
                        return false;
                    default:
                        // back on the field and its scripts settled
                        if (FieldMaps.Controller == null || MapScripts.Busy) return frame > 1800;
                        w.Value = lost ? 1 : 0;
                        return true;
                }
            });
            return w;
        }

        public string Status() => battleError;

        // the package's state compares (SnesEventPackage.Compare), read from the PR's own data:
        //   gil                 the party's gil
        //   riding              the transportation the player rides (transportation.csv id; 0 on foot or dashing)
        //   vehicle_x:<id>,..   a transportation's cell on its map (OwnedTransportationList), x or y: of the first of these
        //   vehicle_y:<id>,..   that stands on one, else of the first the player has; null while there is none
        //   fit:<id>            1 while PR character <id> is in the party and can act (PartyState)
        //   held_monster:<n>    the monster party member n (0-3) caught and holds (PR monster id; 0: none)
        //   facing              the way the player faces, in the SNES games' order (0 up, 1 right, 2 down, 3 left)
        internal static int WalkFacing = -1;    // a test walker's case (SnesEventWalker): the way the party is taken to face
        internal static Action<int[], Action<string>> StartJobs = null;   // the party's first jobs, in a game that has jobs (its PortHosts.cs)

        public int? Quantity(SnesEventVm vm, string name)
        {
            try
            {
                if (name == "gil") return UserDataManager.Instance()?.OwendGil;
                if (PartyState.Quantity(name) is { } ofParty) return ofParty;
                if (name == "facing")
                {
                    if (WalkFacing >= 0) return WalkFacing;     // a walker case says which way the party faces
                    var pl = FieldMaps.Controller?.player;
                    if (pl == null) return null;
                    var v = pl.GetNormalizedDirectionVector();
                    if (Mathf.Abs(v.x) > Mathf.Abs(v.y)) return v.x > 0 ? 1 : 3;
                    return v.y >= 0 ? 0 : 2;
                }
                if (name == "riding")
                {
                    var fc = FieldMaps.Controller;
                    if (fc?.player == null) return null;
                    // the controller's current transportation stays the last one ridden: the player's move state says
                    // whether it is ridden now
                    var ms = fc.player.moveState;
                    if (ms == Last.Entity.Field.FieldPlayerConstants.MoveState.Walk
                        || ms == Last.Entity.Field.FieldPlayerConstants.MoveState.Dush) return 0;
                    return fc.transportation?.CurrentTransportation?.id ?? 0;
                }
                if (name.StartsWith("vehicle_", StringComparison.Ordinal) && name.Length > 10 && name[9] == ':')
                {
                    var ids = name.Substring(10).Split(',').Select(s => int.TryParse(s, out int id) ? id : -1).ToList();
                    var t = UserDataManager.Instance()?.OwnedTransportationList?.ToArray()
                        .Where(v => v != null && ids.Contains(v.Id)).OrderBy(v => v.MapId < 0).ThenBy(v => ids.IndexOf(v.Id)).FirstOrDefault();
                    if (t == null) return null;
                    var pos = t.Position;
                    return Mathf.RoundToInt(name[8] == 'x' ? pos.x : pos.y);
                }
            }
            catch (Exception e) { Log?.Invoke($"quantity {name}: {e.Message}"); }
            Note($"quantity {name}");
            return null;
        }

        // the PR character ids the case word reads: the party where a game module supplies it (FF6's live party),
        // else every character the player owns (all three games keep OwnedCharacterList)
        public Func<IEnumerable<int>> PartyCharacters;

        // DE-E4: bit c set when the package's character c is in the party (phase 1: created, recruited and available
        // read the same)
        public int CaseWord(SnesEventVm vm, SnesEventInstr ins)
        {
            int word = 0;
            try
            {
                var ids = new HashSet<int>();
                if (PartyCharacters != null) ids.UnionWith(PartyCharacters());
                else
                {
                    var owned = UserDataManager.Instance()?.OwnedCharacterList;
                    if (owned != null) foreach (var m in owned.ToArray()) if (m != null) ids.Add(m.Id);
                }
                foreach (var kv in vm.Package.Characters)
                    if (kv.Key < 16 && ids.Contains(kv.Value)) word |= 1 << kv.Key;
            }
            catch (Exception e) { Log?.Invoke($"case word: {e.Message}"); }
            if (ins.Name != "case_party") Note($"{ins.Name} (read as case_party)");
            return word;
        }
    }
}
