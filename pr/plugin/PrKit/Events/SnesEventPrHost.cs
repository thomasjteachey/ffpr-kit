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
    public sealed partial class SnesEventPrHost : ISnesEventHost, ISnesEventMirror, ISnesEventQuantities, ISnesEventScenes
    {
        public SnesEventPackage.PrRoom Room;                 // the PR room the event runs in (its actors), when known
        const string ScriptName = "snes_event_vm";
        readonly PrScriptBuilder script = new PrScriptBuilder(ScriptName);
        readonly Dictionary<int, SnesEventPackage.Ops> afterWarp = new Dictionary<int, SnesEventPackage.Ops>();
        readonly Dictionary<int, List<PrScriptBuilder.Op>> idle = new Dictionary<int, List<PrScriptBuilder.Op>>();
        bool playing, startedInPlayer, eventState;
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
            : MapScripts.ReservedOnly ? "a PR script waits: one of the game's own is reserved for the next map"
            : MapScripts.Busy ? "a PR script waits: the interpreter is busy (" + InterpreterCores.Describe(true) + ")" : null;
        // how long the PR script now playing has played (0: none)
        public int PlayingFrames => playing ? Time.frameCount - playedFrame : 0;

        // each frame: play what gathered once the interpreter is free; see when it is done
        public void Pump()
        {
            var integ = Integrator.Instance;
            if (playing)
            {
                if (Time.frameCount - playedFrame < 2 || MapScripts.MainCoreAlive(integ)) { HoldEventState(); FollowFigure(); return; }
                playing = false;
                viewKept = true;
                if (startedInPlayer && !eventState) FieldMaps.EndEventState();
            }
            // (a script that is over but still held hasn't put the player on its figure's cell yet: the view stays till then)
            if (viewKept && !(SnesEventRunner.Dialect?.ActorFrames > 0 && InterpreterCores.Held() != null)) ReturnView();
            if (script.Empty || integ == null || MapScripts.Busy || StillHeld()) return;
            if (StepsEnding()) return;
            try { BeforeScript?.Invoke(script); }
            catch (Exception e) { Log?.Invoke($"error: {e.Message}"); }
            ViewBack();
            string json;
            try { json = script.ToJson(); }
            catch (Exception e)
            {
                Log?.Invoke($"error building the PR script: {e.Message}");
                Faults.Add($"a PR script that can't be built: {e.Message}");
                script.Clear();
                return;
            }
            LastScript = script.Dump();
            script.Clear();
            plan = null; planOp = null; partyReady = false;
            Scripts++;
            Log?.Invoke($"pr script {Scripts}: {LastScript}");
            ICallbacks cb = null;
            try { cb = new Last.Battle.EventCallBacks().Cast<ICallbacks>(); }
            catch (Exception) { }
            startedInPlayer = FieldMaps.MainGameState == SubSceneManagerMainGame.State.Player;
            integ.SetScriptName($"{ScriptName}_{Scripts}");
            if (!integ.Execute(json, cb, true)) Log?.Invoke($"error: the interpreter took no script {Scripts}");
            Watch(true);
            playing = true;
            playedFrame = Time.frameCount;
        }

        // the view is the player's again after a script
        bool viewKept;
        void ReturnView()
        {
            if (!viewKept) return;
            viewKept = false;
            Watch(false);
        }

        // A script that ended in an error (or with a map that is gone, as when a save is loaded under it) can keep the
        // interpreter, which then takes no other script: after half a second it is let go of.
        const int HeldFrames = 30;
        int heldFrom;
        bool StillHeld()
        {
            if (InterpreterCores.Held() is not { } name) { heldFrom = 0; return false; }
            if (heldFrom == 0) heldFrom = Time.frameCount;
            if (Time.frameCount - heldFrom < HeldFrames) return true;
            heldFrom = 0;
            InterpreterCores.Held(free: true);
            ReturnView();
            Log?.Invoke($"the interpreter still held {name}, which is over: let go");
            return false;
        }

        // A dialect that asks for it ("event_state"): while the event's scripts play the field is in the game's Event state.
        // A map change or a battle leaves the player's state behind it: the event takes it again.
        internal void HoldEventState()
        {
            if (SnesEventRunner.Dialect?.EventState != true) return;
            try
            {
                if (FieldMaps.BeginEventState())
                {
                    if (playing) Log?.Invoke("the field was the player's again while the event's script plays: back to the Event state");
                    eventState = true;
                    settling = StepFrames;
                }
                if (settling > 0 && --settling > 0) FieldMaps.LetStepsEnd();
            }
            catch (Exception e) { Hooks.WarnOnce("snesev-eventstate", e); }
        }

        // A script can't move someone who is on the way (the game's own error, and the script is over): before the first
        // script after the state changed, the step anyone is taking ends (half a second at most).
        const int StepFrames = 30;
        int settling;
        bool StepsEnding()
        {
            HoldEventState();
            if (settling == 0) return false;
            if (settling < StepFrames - 2 && !FieldMaps.LetStepsEnd()) settling = 0;
            return settling > 0;
        }

        // the event is over: the field is the player's again
        public void EndEventState()
        {
            ReturnView();
            LiftNow();
            if (!eventState) return;
            eventState = false;
            try { FieldMaps.EndEventState(); }
            catch (Exception e) { Hooks.WarnOnce("snesev-eventstate", e); }
        }

        // The game's own scenes point the camera at the scripts' entity 0 and back at the player when they end
        // (EventActionScript.RunScript, End). The interpreter puts that entity where the player stands as a script starts.
        static void Watch(bool scene)
        {
            if (SnesEventRunner.Dialect?.ViewFollows == true) Aim(scene);
            else if (!scene && SnesEventRunner.Dialect?.ActorFrames > 0) Aim(false);
        }

        // SnesActors walks the party's figure itself, without the entity 0 of a script: the view goes with the figure. While a
        // script has one, the player it stands for waits, unseen, where the script began, and is put on the figure's cell when
        // it ends: a view that stays with the player jumped there after each walk.
        static void FollowFigure()
        {
            if (!(SnesEventRunner.Dialect?.ActorFrames > 0) || FieldMaps.Controller?.cameraFollowing is not { } view) return;
            try
            {
                if (SnesActors.Figure() is { } figure && (view.TargetEntity == null || view.TargetEntity.Pointer != figure.Pointer)) view.TargetEntity = figure;
            }
            catch (Exception e) { Hooks.WarnOnce("snesev-view", e); }       // (the interpreter throws when its script has no party)
        }

        // Each frame of an event: what a player would see go wrong with the picture is a fault (the walker's and the story
        // player's reports, and the log). The view jumps: two cells or more in a frame, in one room, on a lit screen (a step
        // takes many frames; what put the party there before the event's first script isn't the event's). A room is seen before
        // its time: the game lights it while the curtain is down.
        (float X, float Y, int Room)? viewed;
        string viewFault;
        int scriptsBefore;                              // the event's own scripts are those after these
        const float Cell = 16, Jump = 2 * Cell, Wrap = 100 * Cell;       // (a world's view goes round its edge)

        public void CheckPicture(SnesEventVm vm)
        {
            var was = viewed;
            viewed = null;
            if (!vm.Dialect.RoomsOpenBlack || Scripts == scriptsBefore || away != null || FieldMaps.Active is not { } room || FieldMaps.Controller is not { } fc) return;
            var fade = Il2CppSystem.Fade.FadeManager.Instance;
            if (fade == null) return;
            if (curtain.Down && fade.IsStateFadeIn()) Fault(vm, $"PR map {room.MapId} is seen before the event has set it up");
            if (!(vm.Dialect.ActorFrames > 0) || curtain.Down || !fade.IsStateFadeIn() || fc.cameraFollowing is not { } view || view.TargetEntity == null
                || fc.scrollDummy != null && view.TargetEntity.Pointer == fc.scrollDummy.Pointer) return;
            var at = view.targetPosition;
            viewed = (at.x, at.y, room.Revision);
            if (was is not { } b || b.Room != room.Revision) return;
            float gone = Math.Max(Math.Abs(at.x - b.X), Math.Abs(at.y - b.Y));
            if (gone >= Jump && gone < Wrap) Fault(vm, $"the view jumps {gone / Cell:0.#} cells in a frame on PR map {room.MapId}");
        }

        void Fault(SnesEventVm vm, string what)
        {
            if (viewFault == what) return;
            viewFault = what;
            Log?.Invoke($"fault: {what} (at {vm.Pc:X6})");
            Faults.Add(what);
        }

        // (a scene cut from the game's own scripts is always seen so: its entity 0 goes where the picture is meant to be)
        static void Aim(bool scene)
        {
            var fc = FieldMaps.Controller;
            if (fc?.player == null || fc.cameraFollowing == null || fc.scrollDummy == null) return;
            if (scene) fc.scrollDummy.SetEntityOffset(fc.player);
            fc.cameraFollowing.TargetEntity = scene ? fc.scrollDummy : fc.player;
        }

        // A battle's start (Misc.CallEncount) puts the player where that entity stands, and the party is there again after
        // the fight. Between scripts it stands where the last one began.
        static void ViewHere()
        {
            var fc = FieldMaps.Controller;
            if (fc?.player == null || fc.scrollDummy == null) return;
            fc.scrollDummy.transform.localPosition = fc.player.transform.localPosition;
            fc.scrollDummy.gameObject.layer = fc.player.gameObject.layer;
        }

        public void Reset()
        {
            SnesActors.Reset();
            LiftNow();
            viewed = null; viewFault = null; scriptsBefore = Scripts;
            plan = null; planOp = null; partyReady = false;
            eventState = false;
            settling = 0;
            heldFrom = 0;
            script.Clear();
            OpeningMap = null;
            startMap = FieldMaps.Active?.MapId ?? -1;
            afterWarp.Clear();
            Landing = null;
            left = null;
            steppedOff = null;
            returning = null;
            HandedOver = false;
            if (playing) viewKept = true;
            ReturnView();
            playing = false;
            Together();
            battleError = null;
            nameKept = null;
            raised = false;
            shaking = false;
            lineNumber = -1;
            away = null;
            SnesEventRouter.Offstage = false;
        }

        // the script it plays, ended with the game it belongs to: the interpreter outlives the title screen, and the rest of
        // the script would run in the next game (a fade, a window, a system call that finds no field)
        public string EndScript() =>
            playing && MapScripts.Current?.StartsWith(ScriptName + "_", StringComparison.Ordinal) == true ? InterpreterCores.EndAll() : null;

        // --- the curtain (SnesEventCurtain) -------------------------------------------------------------------

        readonly SnesEventCurtain curtain = new SnesEventCurtain();
        public bool CurtainDown => curtain.Down;
        const float BlackTime = 2;                      // seconds a picture may take to go black
        const double CurtainFade = 0.5;                 // the game's own fade into a room (FieldMap.StartFadeIn)

        // (IsStateFadeOut wants the drawn alpha to be the picture's to the last bit, which a finished fade need not reach)
        internal static bool ScreenBlack => Il2CppSystem.Fade.FadeManager.Instance is { } f
            && (f.IsStateFadeOut() || f.fadeImage is { } i && i.isActiveAndEnabled && f.canvasRenderer is { } r && i.color.a > 0.99f && r.GetAlpha() > 0.99f);

        // a new game's first event: nothing is on the screen before it shows something itself
        public void StartBlack(SnesEventVm vm)
        {
            vm.OnBlack();
            curtain.Lower();
            Blacken();
        }

        internal static void Blacken()
        {
            try { Il2CppSystem.Fade.FadeManager.Instance?.FadeOut(0, new Color(0, 0, 0, 1)); }
            catch (Exception e) { Hooks.WarnOnce("snesev-curtain", e); }
        }

        // the room is seen from here on, once it is all there
        void Open()
        {
            curtain.Lift();
            Picture(true);
            script.Add("Wait", r: new[] { CurtainFade });
        }

        // before a command, in a room nobody sees yet -> whether the command is done with it
        bool Curtained(SnesEventVm vm, SnesEventInstr ins)
        {
            if (ins.Prim == "fade")
            {
                if (!ins.Name.Contains("in")) return true;      // (black already)
                curtain.Lift();
                return false;
            }
            bool seen = curtain.Shows(ins, vm.Dialect.SetUp);
            if (seen && vm.Dark && SnesEventCurtain.Asks(ins)) Log?.Invoke($"{ins.Prim} at {ins.Addr:X6} on a black screen: the room is shown");
            else if (vm.Dark) return false;
            if (seen) Open();
            return false;
        }

        // the event was cut short: the picture is on, without a script
        void LiftNow()
        {
            if (!curtain.Down) return;
            curtain.Lift();
            try { Il2CppSystem.Fade.FadeManager.Instance?.FadeIn((float)CurtainFade, new Color(0, 0, 0, 1)); }
            catch (Exception e) { Hooks.WarnOnce("snesev-curtain", e); }
        }

        // --- primitives ---------------------------------------------------------------------------------------

        public SnesEventWait Run(SnesEventVm vm, SnesEventInstr ins)
        {
            var p = vm.Package;
            string n = ins.Name;
            if (Unseen(vm, ins)) return null;
            if (curtain.Down && Curtained(vm, ins)) return null;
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
                        // a song the text starts: a jingle holds the line until it ends, then the room's song goes on
                        int jingle = 0;
                        if (line is { Song: >= 0 })
                        {
                            if (!line.Jingle) Song(p, line.Song, 0);
                            else if (!p.Songs.TryGetValue(line.Song, out jingle)) Note($"song {line.Song} (no PR song)");
                        }
                        // the item an event last gave, or the number a command has for the line, where its text names them
                        if (ins.Args.TryGetValue("number", out int number)) lineNumber = number;
                        string words = string.Concat(keys.Select(key => GameText.Get(key)));
                        if (words.Contains("(ITEM_N)") && Last.Data.Master.MasterManager.Instance != null &&
                            Master.Get<Last.Data.Master.Content>(lineItem)?.MesIdName is { } itemName)
                            script.Add("Tag", s: new[] { "ITEM_N", itemName });
                        if (words.Contains("(NUM)") && lineNumber >= 0)
                        {
                            string num = $"SNESEV_NUM_{lineNumber}";
                            GameText.Set(num, lineNumber.ToString());
                            script.Add("Tag", s: new[] { "NUM", num });
                        }
                        // a line that closes by itself shares its time out by the letters: Msg waits as long as it is told on every page
                        int letters = keys.Sum(key => GameText.Get(key)?.Length ?? 0);
                        foreach (var key in keys)
                        {
                            if (jingle > 0 && key == keys[^1])
                                script.Add("MsgFunfare", new object[] { 0, 0, jingle }, new[] { key }, comment: $"SNES dialogue {dlg}");
                            else
                                script.Add("Msg", s: new[] { key }, r: line?.Frames > 0 ? new[] { SnesEventPackage.PageSeconds(line.Frames / vm.Dialect.FrameRate, GameText.Get(key), letters) } : null,
                                           comment: $"SNES dialogue {dlg}");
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
                case "item_ask":
                    {
                        // the PR's list of the party's key items; what the player picks, as its SNES number (-1: nothing)
                        script.Add("SysCall", s: new[] { "アイテム選択肢表示" }, comment: $"SNES {ins.Name} {ins.Addr:X6}");
                        SnesEventWait w = null;
                        w = new SnesEventWait(() =>
                        {
                            Pump();
                            if (!Idle) return false;
                            int picked = DataStorage.Instance?.Get("ItemSelection", 0) ?? 0;
                            w.Value = -1;
                            if (picked <= 0) return true;
                            // (one the package has no number for is still another item than the one asked for)
                            w.Value = p.Items.TryGetValue(ins.Arg("item"), out int asked) && asked == picked ? ins.Arg("item") : 0;
                            vm.Trace.Add("pick", $"content {picked}");
                            return true;
                        });
                        return w;
                    }
                case "actor":
                    if (vm.Dialect.ActorFrames > 0) Act(vm, ins); else Actor(vm, ins);
                    if (p.Returns.TryGetValue(ins.Addr, out var ways)) steppedOff = ways;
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
                        if (plan != null && script.Last == planOp) { plan.Wait(frames); return null; }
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
                        if (n.EndsWith("take_all"))
                            return SyncThen(() => vm.Trace.Add("item", $"content {cid}: {PartyState.TakeAll(cid)} taken"));
                        if (!n.EndsWith("remove")) lineItem = cid;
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
                        Song(p, song, Math.Round(ins.Arg("fade_frames") / vm.Dialect.FrameRate, 2));
                        return null;
                    }
                case "song_stop":
                    if (SnesRoomSong.Asked(0, 0) > 0) script.Add("StopEnvSe");
                    script.Add("StopBGM", r: new[] { ins.Args.TryGetValue("fade_frames", out var off) ? Math.Round(off / vm.Dialect.FrameRate, 2) : 0.7 });
                    return null;
                case "song_resume": script.Add("ReplayBgm"); return null;
                case "sound_driver":
                    if (!Splice(vm, ins)) Note(ins.Prim);
                    return Volumes(vm, ins);
                case "starting_jobs":
                    if (StartJobs != null && p.TryOps(ins.Addr, Room?.Id ?? -1, out var setup) && setup.StartingJobs.Length > 0)
                    {
                        Splice(vm, ins);
                        return SyncThen(() => StartJobs(setup.StartingJobs, Log));
                    }
                    Note(ins.Prim);
                    return null;
                case "tiles":
                    if (p.TryOps(ins.Addr, Room?.Id ?? -1, out _)) goto default;
                    if (!SnesEventRouter.TileChange(vm, Room)) Note(ins.Prim);
                    return null;
                case "sound":
                    if (SnesEventRouter.TileChange(vm, Room, queue: false)) return null;
                    if (p.Sounds.TryGetValue(ins.Arg("sound"), out var se)) script.Add("PlaySE", new object[] { se, 1 }, comment: $"SNES sound {ins.Arg("sound"):X2}");
                    else Note($"sound {ins.Arg("sound"):X2} (no PR sound)");
                    return null;
                case "party_restore":
                    {
                        // the party's HP or MP, so much or (the row's `full`) all of it. The SNES leaves out who has fallen; one
                        // whose statuses the event just cleared is up again
                        bool all = ins.Op?.Full >= 0 && ins.Arg("amount") == ins.Op.Full;
                        script.Add(n.StartsWith("hp") ? "RecoveryHP" : "RecoveryMP",
                                   new object[] { all ? 0 : ins.Arg("amount"), all ? 1 : 0, raised ? 1 : 0, n.StartsWith("hp") ? 0 : 1 });
                        return null;
                    }
                case "party_status":
                    {
                        // a mask of the whole party's statuses, by the row's list of the PR's conditions: "keep" cures those
                        // it hasn't, "set" gives those it has, "toggle" turns those it has over, each member's own
                        var states = ins.Op?.Statuses ?? Array.Empty<int>();
                        int bits = ins.Arg("status");
                        if (n.EndsWith("keep"))
                        {
                            if (bits == 0) script.Add("RemoveCondition", new object[] { 0, 0 });
                            else
                                for (int b = 0; b < states.Length; b++)
                                    if ((bits >> b & 1) == 0 && states[b] != 0) script.Add("RemoveCondition", new object[] { states[b], 0 });
                            raised |= Array.IndexOf(states, (int)Last.Defaine.ConditionType.UnableFight) is var ko && ko >= 0 && (bits >> ko & 1) == 0;
                            return null;
                        }
                        bool turn = n.EndsWith("toggle");
                        var members = PartyState.Members();
                        foreach (var m in members)
                            for (int b = 0; b < states.Length; b++)
                                if ((bits >> b & 1) != 0 && states[b] != 0)
                                    script.Add(turn && PartyState.Has(m, states[b]) ? "RemoveCondition" : "AddCondition", new object[] { states[b], m.characterStatusId });
                        return null;
                    }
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
                    if (ins.Args.ContainsKey("frames")) { script.Jolt(Math.Round(ins.Arg("frames") / vm.Dialect.FrameRate, 3)); return null; }
                    shaking = ins.Args.ContainsKey("mode") ? (ins.Arg("mode") & 3) != 0 : !shaking;       // (without a mode: on, and off)
                    script.Add("Shake", new object[] { shaking ? 1 : 0, 1 });
                    return null;
                case "flash": script.Add("Flash", new object[] { 255, 255, 255, 255 }, r: new[] { 0.2 }); return null;
                case "open_door": return OpenDoor(vm);
                case "tint_toggle":
                    script.Add("SysCall", s: new[] { $"{FieldTint.Command} toggle {ins.Arg("red")} {ins.Arg("green")} {ins.Arg("blue")} {ins.Arg("level")} {ins.Arg("frames")}" });
                    return null;
                case "mosaic":
                    {
                        // the picture in ever larger blocks, then back: the PR's scenes do each half with their own effect 3
                        double half = Math.Round(ins.Arg("frames") / 2.0 / vm.Dialect.FrameRate, 3);
                        script.Add("ScreenEffect", new object[] { 3, 0 }, r: new[] { half });
                        script.Add("ScreenEffect", new object[] { 3, 1 }, r: new[] { half });
                        return null;
                    }
                case "party_look":
                    // another member walks for the party: the package's own words for it, once the party has its figure
                    ReadyParty(null);
                    if (!Splice(vm, ins)) Note(ins.Prim);
                    return null;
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
                        if (Unseen(vm, obj, e)) { parked = (x, y); vm.Trace.Add("parked", $"e{e}@{x},{y}"); return null; }
                        vm.Trace.Add("pos", $"e{e}@{x},{y}");
                        var body = new List<PrScriptBuilder.Op> { PrScriptBuilder.Make("SetPos", new object[] { x, y }) };
                        if (ins.Args.TryGetValue("dir", out var dir)) body.Add(PrScriptBuilder.Make("LookAt", new object[] { dir }));
                        script.Puppet(e, body, true, $"SNES object {obj:X2} to ({ins.Arg("x")},{ins.Arg("y")}){(ins.Args.ContainsKey("rel") ? " from the player" : "")}");
                        return null;
                    }
                case "battle": return Battle(vm, ins);
                case "warp": return Warp(vm, ins);
                default:
                    // party, shop, tints, naming, party menu ...: the package's PR ops for this command (the porter's
                    // translation), else nothing yet
                    if (!Splice(vm, ins)) Note(ins.Prim);
                    return Volumes(vm, ins);
            }
        }

        // the volumes the package has this command take what plays to (null: none)
        SnesEventWait Volumes(SnesEventVm vm, SnesEventInstr ins)
        {
            if (!vm.Package.TryOps(ins.Addr, Room?.Id ?? -1, out var ops) || (ops.BgmFade ?? ops.SeFade) == null) return null;
            return SyncThen(() =>
            {
                if (ops.BgmFade is { } song) FadePlayingBgm(song.Volume, song.Seconds);
                if (ops.SeFade is { } se) FadePlayingSounds(se.Volume, se.Seconds);
            });
        }

        // the package's PR ops for this command, if it has some
        bool Splice(SnesEventVm vm, SnesEventInstr ins)
        {
            if (!vm.Package.TryOps(ins.Addr, Room?.Id ?? -1, out var row)) return false;
            if (row.For(vm.State) is not { } ops)
            {
                var (bit, set) = row.When.Find(w => vm.State.Bit(w.Bit) != w.Set);
                vm.Trace.Add("when", $"{ins.Name} {ins.Addr:X6}: {bit:X3} isn't {(set ? "set" : "clear")}");
                return true;
            }
            if (ops.AfterWarp >= 0) afterWarp[ops.AfterWarp] = ops;
            else if (ops.Main.Count > 0 || ops.Blocks.Count > 0)
            {
                if (curtain.Down && ops.Main.Exists(o => o.Mnemonic is "FadeIn" or "ChangeMap")) curtain.Lift();     // (lights the room itself, or leaves it)
                Raw(vm, ops, $"SNES {ins.Name} {ins.Addr:X6}");
            }
            Write(vm, ops.Bits);
            if (ops.Ends)
            {
                Landing = null;
                HandedOver = true;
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

        int lineItem;           // the content id of the item an event last gave (a line's "Received ...!")
        int lineNumber = -1;    // the number a command has for a line that names one (an inn's price)
        bool raised;            // the event cleared the party's statuses, a fall included
        bool shaking;           // a shake that is on until the next command (FF IV's stays on over maps and events)
        string nameKept;        // name_check: the name kept aside (null: none)

        // the event ended in a script of the remaster's that goes on with the scene
        public bool HandedOver { get; private set; }

        // where the event's last warp put the party: the SNES map and cell it names, and the cell of the PR room
        public (int SnesMap, int X, int Y, (int X, int Y) Cell)? Landing { get; private set; }

        void Arrive(SnesEventVm vm, SnesEventInstr ins, (int PrMap, int Point, int SnesMap) warp)
        {
            Room = vm.Package.ByPrMap(warp.PrMap, warp.SnesMap)?.Pr;
            Together();
            vm.State.OnMap.Clear();         // (who the event hid or showed in the room before: this one's objects have the same numbers)
            SnesEventRouter.Arrived(warp.PrMap, warp.SnesMap);
            SnesEventRouter.Settle();
            Landing = SnesEventRunner.PlayerCell() is { } cell ? (warp.SnesMap, ins.Arg("x"), ins.Arg("y"), cell) : null;
            SnesRoomSong.Entered(warp.SnesMap, true);
            if (shaking) script.Add("Shake", new object[] { 1, 1 });         // (the next room shakes too)
            // the warp's own ops (the vehicle it says the party arrives on), then those another command keeps for the arrival
            if (OwnRow(vm, ins) is { } own)
            {
                if (own.Ride > 0 && SnesEventRunner.PlayerCell() is { } at) Board(vm, own.Ride, warp.PrMap, at);
                Raw(vm, own, $"SNES {ins.Name} {ins.Addr:X6}");
            }
            if (afterWarp.Remove(ins.Addr, out var ops)) Raw(vm, ops, $"SNES arrival {ins.Addr:X6}");
        }

        // a command's row whatever room it runs in, as the story is now
        static SnesEventPackage.Ops OwnRow(SnesEventVm vm, SnesEventInstr ins) => vm.Package.TryOps(ins.Addr, -1, out var row) ? row.For(vm.State) : null;

        // the party on a transportation of its own, on a cell
        void Board(SnesEventVm vm, int row, int prMap, (int X, int Y) at)
        {
            row = vm.Package.Vehicle(vm.State, row);
            script.Add("SetVehicle", new object[] { row, prMap, at.X, at.Y, 2, 3 });
            if (vm.Package.VehicleCalls.TryGetValue(row, out var call)) script.Add("SysCall", s: new[] { call });
            vm.Trace.Add("ride", row.ToString());
        }

        // a row's ops, each vehicle as the story fits it out
        void Raw(SnesEventVm vm, SnesEventPackage.Ops ops, string why) =>
            script.AddRaw(vm.Package.VehicleRows.Count == 0 ? ops.Main : ops.Main.Select(o => vm.Package.Meant(vm.State, o)).ToList(), ops.Blocks, why);

        // story state the VM keeps that the PR's own systems read too: a learned flag tie, a character joining or leaving,
        // an event word the PR keeps (the package's ops); an NPC's show bit shows or hides its actor in this room
        public bool Mirror(SnesEventVm vm, SnesEventInstr ins)
        {
            bool done = Splice(vm, ins);
            if (ins.Prim == "event_bit") VehicleRows.Written(vm.Package, vm.State, ins.Arg("bit"), script);
            if (ins.Prim == "event_bit" && !vm.Dialect.NpcSwitchesAtLoad && Room != null && vm.SnesMap >= 0 && vm.Package.Maps.TryGetValue(vm.SnesMap, out var m))
            {
                int bit = ins.Arg("bit");
                bool on = !ins.Name.EndsWith("clear", StringComparison.Ordinal);
                foreach (var npc in m.Npcs)
                {
                    if (npc.ShowBit != bit || !Room.Entities.TryGetValue(vm.Dialect.NpcFirst + npc.Index, out var e)) continue;
                    done |= Appear(e, on, $"SNES NPC {npc.Index} show bit {bit:X3}");
                }
                // the objects that stand in such an NPC's place go with the last of the NPCs they stand for
                foreach (var row in Room.Stands)
                    if (m.Npcs.Exists(n => n.ShowBit == bit && Array.IndexOf(row.Value, n.Index) >= 0) &&
                        (on || !SnesEventRouter.StandsFor(m, row.Value, bit)))
                        done |= Appear(row.Key, on, $"stands for an SNES NPC, show bit {bit:X3}");
            }
            return done;
        }

        // an NPC's object comes on the field or leaves it, in step with the scene -> whether it did
        bool Appear(int e, bool on, string why)
        {
            if (!OnField(e) || !SnesEventRouter.Stage(e, on)) return false;        // (not there: nothing to hide)
            SnesEventRouter.SentOff(e, !on);
            script.Puppet(e, new List<PrScriptBuilder.Op> { PrScriptBuilder.Make(on ? "Show" : "Hide") }, true, why);
            return true;
        }

        void PlaceParty(int x, int y) =>
            script.Puppet(-1001, new List<PrScriptBuilder.Op> { PrScriptBuilder.Make("SetPos", new object[] { x, y }) },
                true, $"SNES party to ({x},{y})", SnesEventRunner.Dialect?.ViewFollows == true
                    ? new List<PrScriptBuilder.Op> { PrScriptBuilder.Make("SetPos", new object[] { x, y }) } : null);

        internal SnesEventPackage.StartInfo OpeningMap;
        int startMap = -1;      // the PR map the event started in

        // the game's own map change
        internal static void Goto(int prMap, int point)
        {
            var ld = new LoadData();
            ld.NextMapData(prMap, point, ViewType.Normal);
            Object.FindObjectOfType<MainGame>()?.eventProcedure?.EventGotoMap(ld, false, false);
        }

        // a warp: what gathered plays, then the PR map change (the package's arrival: map and point); the event goes on
        // once the new room is on the field and its own load script is done
        SnesEventWait Warp(SnesEventVm vm, SnesEventInstr ins)
        {
            if (!vm.Package.TryWarp(ins.Addr, vm.SnesMap, startMap, out var w)) { Note($"warp to SNES map {ins.Arg("map")} (no PR arrival)"); return null; }
            if (OpeningMap is { } opening && opening.Warp == ins.Addr && opening.Map == w.PrMap && opening.Point == w.Point &&
                opening.SnesMap == w.SnesMap && FieldMaps.Active?.MapId == w.PrMap)
            {
                OpeningMap = null;
                Arrive(vm, ins, w);
                Log?.Invoke($"warp: SNES map {w.SnesMap} -> PR map {w.PrMap} point {w.Point} (already on the opening map)");
                return null;
            }
            left = null;
            steppedOff = null;
            if (OwnRow(vm, ins)?.Left == true && vm.State.Left is { } was && was.SnesMap == w.SnesMap && vm.Package.WorldArrival(was.SnesMap, was.X, was.Y) is { } there)
                w = (there.PrMap, there.Point, w.SnesMap);
            if (OwnRow(vm, ins) is { } row && (row.Ahead || row.Scenes.Count > 0))
            {
                Later(vm, ins, w);
                return row.Scenes.Count > 0 ? Play(vm, ins, row) : null;
            }
            return ToMap(vm, w, $"SNES {ins.Name} {ins.Addr:X6}", ins.Arg("parent") == 0, () => { Arrive(vm, ins, w); Onstage(vm); },
                OwnRow(vm, ins)?.View ?? 0, ins.Op?.Light != "in");
        }

        // the PR map change to a package's arrival, once what gathered has played; then arrived() in the new room.
        // keep: Teleport's world spot stays the one noted before; view: the ViewType the map opens in; curtained: not for a
        // command that lights the room by itself before the event goes on
        SnesEventWait ToMap(SnesEventVm vm, (int PrMap, int Point, int SnesMap) w, string why, bool keep, Action arrived, int view = 0, bool curtained = true)
        {
            int stage = 0, frame = 0, from = -1;
            float asked = 0;
            bool off = false, dark = false, blind = vm.Dialect.RoomsOpenBlack && curtained;
            return new SnesEventWait(() =>
            {
                frame++;
                switch (stage)
                {
                    case 0:
                        Pump();
                        if (!Idle) return false;
                        if (left == null && SnesEventRunner.PlayerCell() is { } stood && FieldMaps.Active is { } room)
                            left = (room.MapId, vm.SnesMap, stood, Quantity(vm, "facing") ?? 2);
                        // off what the party rides first, as the remaster's own scenes do before a map change
                        if (!off && Quantity(vm, "riding") is int ridden && ridden > 0 && vm.Package.RideOff.TryGetValue(ridden, out var down))
                        {
                            off = true;
                            Raw(vm, down, $"{why}: off vehicle {ridden}");
                            return false;
                        }
                        if (blind && !dark)
                        {
                            (dark, asked) = (true, Time.realtimeSinceStartup);
                            if (!ScreenBlack) { Picture(false); return false; }
                        }
                        if (blind && !ScreenBlack && Time.realtimeSinceStartup - asked < BlackTime) return false;
                        float black = blind ? Time.realtimeSinceStartup - asked : 0;
                        if (Object.FindObjectOfType<MainGame>()?.eventProcedure is not { } ep) return frame > 600;
                        from = FieldMaps.Active?.Revision ?? -1;
                        var ld = new LoadData();
                        ld.NextMapData(w.PrMap, w.Point, (ViewType)view);
                        SnesRoomSong.Leaving(w.SnesMap);
                        if (keep) WorldReturn.Keep();
                        ep.EventGotoMap(ld, blind, false);          // (skipFade: the room stays black, as for the game's own scenes)
                        if (blind) curtain.Lower();
                        else curtain.Lift();                        // (the one before it may have been left unseen)
                        Log?.Invoke($"warp: SNES map {w.SnesMap} -> PR map {w.PrMap} point {w.Point}" +
                            (black >= BlackTime ? $": the screen wasn't black after {black:0.0} s: {Harness.FadeInfo()}" : ""));
                        stage = 1; frame = 0; asked = Time.realtimeSinceStartup;
                        return false;
                    default:
                        var now = FieldMaps.Active;
                        bool there = now != null && now.Value.MapId == w.PrMap && now.Value.Revision != from;
                        if (!there || MapScripts.Busy)
                        {
                            if (Time.realtimeSinceStartup - asked < LoadTime) return false;
                            string open = $"PR map {w.PrMap} {(there ? "never got its script done" : "never opened")}: {FieldLoads.Describe()}";
                            Log?.Invoke($"warp: {open}");
                            Faults.Add(open.Replace(';', ','));
                            return true;
                        }
                        if (blind) Log?.Invoke($"warp: PR map {w.PrMap} there after {Time.realtimeSinceStartup - asked:0.0} s");
                        arrived();
                        return true;
                }
            });
        }

        // where the event's last warp took the party from: the PR room, its SNES map, the cell and the way it faced
        (int PrMap, int SnesMap, (int X, int Y) Cell, int Facing)? left;
        Dictionary<int, (int PrMap, int Point)> steppedOff;     // the event walked the party off the room's edge: its ways back
        SnesEventWait returning;
        public bool Returning => returning != null;

        // An event that ends with the party off the room's edge: the SNES game takes it back to the very cell the event's
        // warp took it from, turned round. The way back lands by the event's trigger; the party is put on its own cell from
        // there. -> whether nothing is left to do
        public bool Returned(SnesEventVm vm)
        {
            if (!BackInRoom(vm)) return false;
            if (!curtain.Down) return true;
            Open();                                                 // (nobody is left in the dark by an event that is over)
            return false;
        }

        bool BackInRoom(SnesEventVm vm)
        {
            if (returning == null && away != null)
            {
                var back = Back(vm);
                bool there = false;
                returning = new SnesEventWait(() =>
                {
                    if (!there) { there = back.Poll(); return false; }
                    Pump();
                    return Idle;
                });
            }
            if (returning == null)
            {
                if (left is not { } at || steppedOff == null || !steppedOff.TryGetValue(at.SnesMap, out var to)) return true;
                Log?.Invoke($"the party left the room by its edge: back to SNES map {at.SnesMap}");
                Landing = null;
                bool placed = false;
                var go = ToMap(vm, (to.PrMap, to.Point, at.SnesMap), "the way back", true, () =>
                {
                    vm.Moved(at.SnesMap);
                    Room = vm.Package.ByPrMap(to.PrMap, at.SnesMap)?.Pr;
                    SnesEventRouter.Arrived(to.PrMap, at.SnesMap);
                    SnesEventRouter.Settle();
                    SnesRoomSong.Entered(at.SnesMap, true);
                    var ops = new List<PrScriptBuilder.Op>();
                    if (at.PrMap == to.PrMap) ops.Add(PrScriptBuilder.Make("SetPos", new object[] { at.Cell.X, at.Cell.Y }));
                    ops.Add(PrScriptBuilder.Make("LookAt", new object[] { at.Facing ^ 2 }));
                    script.Puppet(-1001, ops, true, "the party back where it stood");
                });
                returning = new SnesEventWait(() =>
                {
                    if (!placed) { placed = go.Poll(); return false; }
                    Pump();
                    return Idle;
                });
            }
            if (!returning.Poll()) return false;
            returning = null;
            steppedOff = null;
            return true;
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

        // the package's PR id of an SNES song starts; 0, or a song 0 the package doesn't have, is silence
        void Song(SnesEventPackage p, int song, double fade)
        {
            if (!p.Songs.TryGetValue(song, out var bgm) && song != 0) { Note($"song {song} (no PR song)"); return; }
            int before = SnesRoomSong.Asked(bgm, p.Ambience.TryGetValue(song, out var place) ? place : 0);
            if (place > 0) script.Add("PlayEnvSe", new object[] { place, 1 }, comment: $"SNES song {song}");
            else if (before > 0) script.Add("StopEnvSe");
            if (bgm <= 0) script.Add("StopBGM", r: new[] { 0.0 }, comment: $"SNES song {song}");
            else script.Add("PlayBGM", new object[] { bgm, 1 }, r: new[] { fade }, comment: $"SNES song {song}");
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

        // the shut door near the party opens, by the room's own script: the first in the 16 by 16 cells around it, 7 to its
        // left and above, in rows from the top (FF IV looks for the door's tile there). An open one is no shut door.
        SnesEventWait OpenDoor(SnesEventVm vm)
        {
            string script = null;
            (int X, int Y) door = default;
            return new SnesEventWait(() =>
            {
                if (script != null)
                {
                    if (MapScripts.Busy) return false;
                    if (Barred(door) is { } bar)        // (its script ran and the way is still shut: a room without the door's own things)
                    {
                        Log?.Invoke($"error: door at ({door.X},{door.Y}) stays shut: {script}");
                        vm.Trace.Add("door", $"stays shut ({door.X},{door.Y})");
                        Faults.Add($"the door at {door.X},{door.Y} stays shut: something stands on {bar.X},{bar.Y}");
                    }
                    return true;
                }
                Pump();
                if (!Idle) return false;
                var room = SnesEventRouter.Current()?.Pr;
                if (room == null || !(SnesEventRunner.PlayerCell() is { } cell)) { Note("open_door (no PR room)"); return true; }
                var (px, py) = room.SnesCell(cell.X, cell.Y);
                int visit = FieldMaps.Active?.Revision ?? -1;
                var flags = Last.Interpreter.DataStorage.Instance;
                foreach (var d in room.Doors)                       // (in the rows' order)
                {
                    if (d.X < px - 7 || d.X > px + 8 || d.Y < py - 7 || d.Y > py + 7) continue;
                    if (opened.Contains((visit, d.X, d.Y)) || d.Category != null && flags != null && flags.Get(d.Category, d.Flag) != 0) continue;
                    string why = MapScripts.Start(d.Script);
                    Log?.Invoke($"door at ({d.X},{d.Y}): {d.Script}{(why == null ? "" : ": " + why)}");
                    if (why != null) return true;
                    opened.Add((visit, d.X, d.Y));
                    door = (d.X, d.Y);
                    script = d.Script;
                    return false;
                }
                vm.Trace.Add("door", $"none shut near ({px},{py})");
                return true;
            });
        }
        static readonly HashSet<(int Visit, int X, int Y)> opened = new HashSet<(int, int, int)>();
        // what went wrong without stopping the event: doors whose script left them shut, scripts that couldn't be built (a walker case says so)
        internal static readonly List<string> Faults = new List<string>();

        // the first room cell of a door (two cells high, `door` its upper one on the SNES map) that something still stands on;
        // the party's own cell isn't: scenes open the door it comes out of
        static (int X, int Y)? Barred((int X, int Y) door)
        {
            var fc = FieldMaps.Controller;
            if (fc?.player == null || !(SnesEventRouter.Current()?.Pr is { } room)) return null;
            for (int k = 0; k < 2; k++)
            {
                var at = room.Cell(door.X, door.Y);
                if (SnesEventRunner.PlayerCell() is { } party && party.X == at.X && party.Y == at.Y + k) continue;
                if (!SnesEventRunner.Walkable(fc, fc.player, at.X, at.Y + k)) return (at.X, at.Y + k);
            }
            return null;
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
            if (dx != 0 || dy != 0) SnesPeople.Moved(e);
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
            bool party = vm.Dialect.IsParty(ins.Object);
            var view = party && vm.Dialect.ViewFollows && body.Exists(o => o.Mnemonic == "Move")
                ? body.Where(o => o.Mnemonic is "Move" or "Wait").Select(o => PrScriptBuilder.Make(o.Mnemonic, o.I, o.S, o.R)).ToList() : null;
            Apart(party, e, body, seen, dx, dy);
            script.Puppet(e, body, ins.Wait || !vm.Dialect.QueuesBeside, $"SNES object {ins.Object:X2}", view);
        }

        // The SNES can hide the party and play whoever walks for it with an object of the room (somebody who stays, bows or
        // falls while the view goes on): two things there, one figure to the remaster, which took both's steps and left the
        // party cells away. While both are out, the figure takes the object's steps and the party's only move the view; when
        // the party shows again, the figure stands where the party's own steps led.
        // Walker: who walks for the party while a scene plays (PR character id, 0: nobody). Set where the SNES's party is an
        // object of its own; elsewhere the characters' objects are the party, and nothing is apart.
        internal static Func<int> Walker = null;
        bool partyHid, walkerOut;       // the party's object is hidden; the walker's own one shows
        (int X, int Y) apart, shown;    // the hidden party's cell from the figure's: now, and where the last script left the view
        int apartDir;                   // the way the hidden party faces
        (int X, int Y)? parked;         // where the scene put the walker's own object while nobody sees it

        // The walker's own object, off the field on the SNES (its switch is off and no scene has shown it): the figure is the
        // party's alone, and goes to the object's cell only when the scene brings that on. (FF V's way out of the Wind
        // Shrine's crystal room parks it in a corner of the entrance: the party stood in the wall there, shut in.)
        bool Unseen(SnesEventVm vm, int obj, int e) =>
            Walker != null && e < 0 && !walkerOut && e == -Walker() && vm.Package.Maps.TryGetValue(vm.SnesMap, out var m) &&
            m.Npcs.Find(n => vm.Dialect.NpcFirst + n.Index == obj) is { } npc && !SnesEventRouter.SwitchOn(npc);

        void Apart(bool party, int e, List<PrScriptBuilder.Op> body, string seen, int dx, int dy)
        {
            if (Walker == null || !party && (e >= 0 || e != -Walker())) return;
            void Drop(string mnemonic) => body.RemoveAll(o => o.Mnemonic == mnemonic);
            if (!party)
            {
                if (seen == "show")
                {
                    walkerOut = true;
                    if (parked is { } at) body.Insert(0, PrScriptBuilder.Make("SetPos", new object[] { at.X, at.Y }));
                    parked = null;
                }
                if (partyHid && walkerOut) apart = (apart.X - dx, apart.Y - dy);
                if (seen == "hide" && walkerOut)
                {
                    walkerOut = false;
                    if (!partyHid) Drop("Hide");        // the party shows by now: the figure is its own
                }
                return;
            }
            if (seen == "hide")
            {
                (partyHid, apart, apartDir) = (true, (0, 0), 2);
                if (walkerOut) Drop("Hide");
                return;
            }
            if (!partyHid) return;
            foreach (var o in body)
                if (o.Mnemonic is "Move" or "LookAt") apartDir = Convert.ToInt32(o.I[0]);
            if (walkerOut)
            {
                apart = (apart.X + dx, apart.Y + dy);
                body.RemoveAll(o => o.Mnemonic != "Show");
            }
            if (seen != "show") return;
            if (apart != (0, 0)) body.Insert(0, PrScriptBuilder.Make("SetPos", new object[] { apart.X, apart.Y, apartDir, 1, e }));
            (partyHid, apart) = (false, (0, 0));
        }

        // Before a script: the view starts at the figure, so while the party is apart from it, back to where the last one left it
        void ViewBack()
        {
            if (shown != (0, 0))
                script.First(PrScriptBuilder.View, new List<PrScriptBuilder.Op> { PrScriptBuilder.Make("SetPos", new object[] { shown.X, shown.Y, 0, 1, -1001 }) });
            shown = apart;
        }

        // --- a dialect whose commands name one action each, in the SNES game's own time ("actors": SnesActorPlan) ----------

        SnesActorPlan plan;                 // what gathers, and the script's op that plays it (SnesActors)
        PrScriptBuilder.Op planOp;
        bool partyReady;                    // the script has the party's figure

        void Act(SnesEventVm vm, SnesEventInstr ins)
        {
            if (plan == null || script.Last != planOp)
            {
                plan = new SnesActorPlan();
                script.Add("SysCall", s: new[] { $"{SnesActors.Command} {SnesActors.New(plan)}" });
                planOp = script.Last;
            }
            int time = curtain.Down && ins.Actions.Max(a => a.Frames) > 0 ? 1 : ins.Actions.Max(a => a.Frames);     // (nobody sees how long it takes)
            int e = time == 0 ? NoEntity : Entity(vm, ins.Object);
            if (e == SnesActorPlan.Party) ReadyParty(planOp);
            plan.Add(e == NoEntity ? Array.Empty<SnesAct>() : ins.Actions.Where(a => a.Name != "walk_anim_toggle")
                         .Select(a => new SnesAct { Entity = e, Name = a.Name, Args = a.Args, Frames = a.Frames, Still = a.Still }), time, ins.Wait);
        }

        // the game puts the party's figure in the player's place for a script that plays it: an empty part does (before an op
        // that is there already, or as the next)
        void ReadyParty(PrScriptBuilder.Op op)
        {
            if (partyReady) return;
            partyReady = true;
            void Add() => script.Puppet(SnesActorPlan.Party, new List<PrScriptBuilder.Op> { PrScriptBuilder.Make("Nop") }, true, "the party's figure");
            if (op == null) Add(); else script.Before(op, Add);
        }

        void Together() { partyHid = walkerOut = false; apart = shown = (0, 0); parked = null; }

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

        // what a battle's own commands before it (Pack.Before: a party of its own) changed for the fight is put back here, as the
        // battle is left and before the field is shown
        // how long a map or a fight may take to come up, in real seconds: loading takes its time however many frames the game
        // draws meanwhile, and a map change asked for before the last one is through leaves the field in neither
        const float LoadTime = 60f;

        public static Action FightOver;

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
            if (pp.Before is { } before) Raw(vm, before, $"SNES battle {pack}");
            int party = pp.Choose(Rng);
            int stage = 0, frame = 0;
            float asked = 0;
            bool lost = false;
            Spot from = default;
            SnesEventWait w = null;
            w = new SnesEventWait(() =>
            {
                frame++;
                switch (stage)
                {
                    case 0:
                        Pump();
                        if (!Idle || MapScripts.Busy) return false;
#if FF4_BUILD
                        // The field script can be over but still hold the interpreter after a party
                        // change. Apply the same release check as Pump before the next script, or
                        // Execute rejects the battle script and the monsters never get their turns.
                        if (StillHeld()) return false;
#endif
                        from = Spot.Now();
                        ViewHere();
                        if (PositionMarks) vm.Trace.Add("pos", "battle " + SnesEventRunner.Positions());
                        var r = Harness.StartBattle(party);
                        if (r.StartsWith("error")) { battleError = r; Log?.Invoke($"battle {party}: {r}"); return frame > 600; }
                        Log?.Invoke($"battle: pack {pack} -> PR party {party}: {r}");
                        stage = 1; frame = 0; asked = Time.realtimeSinceStartup;
                        return false;
                    case 1:
                        if (Harness.InBattle) { stage = 2; frame = 0; }
                        else if (Time.realtimeSinceStartup - asked > LoadTime) { Log?.Invoke($"battle {party} didn't start"); return true; }
                        return false;
                    case 2:
                        if (Harness.InBattle)
                        {
                            try
                            {
                                var end = BattlePlugManager.Instance()?.BattleEndJugment?.GetEndJugment().ToString();
                                if (end == "Lose" || LostFights.Lost) { lost = true; w.Value = 1; }
                            }
                            catch (Exception) { }
                            if (TestBattles && frame % 30 == 1) Harness.TestBattleTurn();
                            return false;
                        }
                        stage = 3; frame = 0; asked = Time.realtimeSinceStartup;
                        FightOver?.Invoke();
                        return false;
                    default:
                        // back on the field (its room is loaded again and shown), its own fade-in over and its scripts settled
                        bool there = FieldMaps.Active != null && FieldMaps.MainGameState != SubSceneManagerMainGame.State.Battle;
                        if (there && from.Back(Log) && PositionMarks) vm.Trace.Add("pos", "back " + SnesEventRunner.Positions());
                        // (a lost one has no field to come back to: its event waits behind the Game Over menu, however long that
                        // stays open, and ends with its game, SnesEventRunner.Leave)
                        if (!there || FieldMaps.Controller == null || FieldMaps.Resuming || MapScripts.Busy)
                            return !lost && Time.realtimeSinceStartup - asked > LoadTime;
                        if (PositionMarks) vm.Trace.Add("pos", "after " + SnesEventRunner.Positions());
                        return true;
                }
            });
            return w;
        }

        // Where the party stood as an event's battle began. The game builds the field anew after a battle: the party is put
        // back there, facing as before, when it stands elsewhere.
        struct Spot
        {
            int map;
            (int X, int Y) cell;
            Vector2 facing;
            LayerSetting.Layers floor;
            bool known;

            public static Spot Now()
            {
                var pl = FieldMaps.Controller?.player;
                if (pl == null || SnesEventRunner.PlayerCell() is not { } at) return default;
                return new Spot { known = true, map = UserDataManager.Instance().CurrentMapId, cell = at, facing = pl.GetNormalizedDirectionVector(),
                                  floor = SnesEventRunner.Floor(pl) };
            }

            // the party put back there, as soon as the field is there again. -> true: it stood elsewhere
            public bool Back(Action<string> log)
            {
                var fc = FieldMaps.Controller;
                if (!known || fc?.player == null || UserDataManager.Instance().CurrentMapId != map) return false;
                if (SnesEventRunner.PlayerCell() is not { } at) return false;
                var on = SnesEventRunner.Floor(fc.player);
                if (at == cell && on == floor) return false;
                SnesEventRunner.ToFloor(fc, floor);
                SnesEventRunner.Place(fc, cell.X, cell.Y);
                fc.player.LookAt(facing);
                log?.Invoke($"after the battle the party stood on ({at.X},{at.Y}) {on}: put back on ({cell.X},{cell.Y}) {floor}");
                return true;
            }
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
        // a game whose player picks who walks for the party (its PortHosts.cs): who walks while a scene plays, before each of
        // its scripts, and the player's pick again once the event is over
        internal static Action<PrScriptBuilder> BeforeScript = null;
        internal static Action AfterEvent = null;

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
