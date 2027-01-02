using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Net;
using System.Net.Sockets;
using System.Reflection;
using System.Text;
using System.Threading;
using HarmonyLib;
using Il2CppSystem.Input;
using Last.Battle;
using Last.Data.User;
using Last.Management;
using Last.Map;
using UnityEngine;
using Object = UnityEngine.Object;

namespace PrKit
{
    // Play the game headless by commands: one line in, one line back, over 127.0.0.1:47811 (the
    // client is tools/game_harness.py). Started by a test run's request (harness=1; TestRun.cs),
    // so saves are blocked and the sound is off. Generalised from a mod's GameHarness (2026-11-07).
    //
    // Built in (any PR):
    //   ping | help | state | press <key> [hold frames] | wait <frames> | skipmsg on|off | newgame
    //   | slots | load [slot] | warp <map> [point] | script <name> | speed [x] | battle <party> | encount <party>
    //   | log | shot <file.png> [width [height]] | shotinfo | title | idle <minutes> | fast on|off
    //   | turbo [on [k] | k | off] (the frame clock: a headless run's frame skip) | clock | quit
    // A test run's game also skips the opening logos (SkipLogosInTestRun: batch mode only, never a player's game).
    // Clients: any number at once (each its own thread; their commands run one at a time on the main
    // thread, in arrival order), and a new one any time after another left: the test runner keeps one game
    // up across its batches ("warm", tools/test_batch.py, 2026-11-20). "idle <minutes>" makes a game with no
    // client and no command for that long quit by itself (the mod's own "quit"), and quit at once when
    // Wow.exe starts (the user plays: no idle test game in the way).
    // Keys: action cancel menu up down left right pageup pagedown switchleft switchright start select
    // shortcut. A press answers the game's own input checks (InputListener.GetKeyDown/GetKey/GetKeyUp,
    // AnyKey*) for that key: down on its first frame, held `hold` frames (3), up on the next; the
    // reply comes once it's released and 3 quiet frames passed.
    //
    // A mod adds its own:  Harness.Register("party", args => "...", "party: the party's levels");
    // a handler that returns null is called again every frame (with tick = 1, 2, ...) until it
    // answers or two minutes pass:  Harness.Register("untilbattle", (args, tick) => InBattle ? "in battle" : null, ...)
    // and adds to "state":  Harness.StateParts.Add(() => $"espers {n}");
    public static partial class Harness
    {
        public const int DefaultPort = 47811;
        public static bool Active { get; private set; }
        public static int Port { get; private set; } = DefaultPort;
        public static bool SkipMessages;   // a script's message box completes at once (skipmsg on)
        static bool logScriptMessages;
        public static readonly List<Func<string>> StateParts = new List<Func<string>>();

        public delegate string Handler(string[] args, int tick);

        sealed class Call
        {
            public string Line;
            public string[] Args;
            public readonly ManualResetEventSlim Done = new ManualResetEventSlim(false);
            public string Reply;
            public int Tick;
            public Handler Handler;
            public float Since;
        }

        static readonly ConcurrentQueue<Call> calls = new ConcurrentQueue<Call>();
        static readonly Dictionary<string, (Handler Run, string Help)> commands =
            new Dictionary<string, (Handler, string)>(StringComparer.OrdinalIgnoreCase);
        static Call pending;
        static Thread thread;

        // the warm game's idle quit: connected clients, the last command or connection change (Environment.TickCount64)
        static int clients;
        static long lastActivity = Environment.TickCount64;
        public static float IdleQuitSeconds;   // > 0: quit after this long with no client and no command ("idle <minutes>")
        static long wowCheckAt;
        static bool idleQuitting;
        static void Touch() => Interlocked.Exchange(ref lastActivity, Environment.TickCount64);

        // the press under way: its key (by pointer) and a second one held with it, first frame, release frame, quiet-until frame
        static IntPtr pressKey = IntPtr.Zero;
        static IntPtr[] pressWith = Array.Empty<IntPtr>();
        static int pressFrom, pressUntil, quietUntil, waitUntil;

        // in a class of its own: the game's Key type loads on the first press, not with Harness, so code that only
        // registers commands (Harness.Register) runs without the game's assemblies (the kit's offline tests)
        static class KeyNames
        {
            internal static readonly Dictionary<string, Func<Key>> All = new Dictionary<string, Func<Key>>(StringComparer.OrdinalIgnoreCase)
            {
                ["action"] = () => Key.Action, ["cancel"] = () => Key.Cancel, ["menu"] = () => Key.Menu,
                ["up"] = () => Key.Up, ["down"] = () => Key.Down, ["left"] = () => Key.Left, ["right"] = () => Key.Right,
                ["pageup"] = () => Key.PageUp, ["pagedown"] = () => Key.PageDown, ["switchleft"] = () => Key.SwitchLeft,
                ["switchright"] = () => Key.SwitchRight, ["start"] = () => Key.Start, ["select"] = () => Key.Select,
                ["shortcut"] = () => Key.Shortcut, ["stickl"] = () => Key.StickL, ["stickr"] = () => Key.StickR,
            };
        }

        // the word a press takes for a key of the game's own (null: none)
        internal static string KeyName(Key key) => KeyNames.All.Where(n => n.Value() == key).Select(n => n.Key).FirstOrDefault();

        public static void Register(string name, Func<string[], string> run, string help) =>
            Register(name, (args, tick) => tick == 0 ? run(args) ?? "" : "", help);

        public static void Register(string name, Handler run, string help)
        {
            commands[name] = (run, help);
            Publish(name, run, help);
        }

        // Every plugin's commands, process-wide (2026-12-10). Each plugin compiles its own copy of the kit, so the
        // command tables are apart, and only the harness whose request started the run listens: a plugin beside it
        // answered "unknown command" for its own commands. Register also publishes each command in AppDomain data as
        // framework types (Func<string[], int, string>: args, tick -> the reply, or null to be called again next
        // frame); the listening harness answers a name it doesn't know with another copy's command, on the main
        // thread like its own. Its own commands always win. "help" names the others.
        public const string SharedPrefix = "prkit.harness.shared.";
        const string SharedNamesKey = "prkit.harness.sharednames";

        static void Publish(string name, Handler run, string help)
        {
            try
            {
                var d = AppDomain.CurrentDomain;
                Func<string[], int, string> f = (args, tick) => run(args, tick);
                d.SetData(SharedPrefix + name, f);
                d.SetData(SharedPrefix + name + ".help", help);
                lock (d)
                {
                    if (!(d.GetData(SharedNamesKey) is List<string> names)) d.SetData(SharedNamesKey, names = new List<string>());
                    if (!names.Contains(name)) names.Add(name);
                }
            }
            catch (Exception e) { Hooks.WarnOnce("harness-publish", e); }
        }

        // a command another plugin published (a kit copy older than the registry shares with Share: tick 0 only)
        static bool SharedCommand(string name, out (Handler Run, string Help) cmd)
        {
            var d = AppDomain.CurrentDomain;
            string help = d.GetData(SharedPrefix + name + ".help") as string ?? name + ": another plugin's command";
            switch (d.GetData(SharedPrefix + name))
            {
                case Func<string[], int, string> f: cmd = ((args, tick) => f(args, tick), help); return true;
                case Func<string[], string> old: cmd = ((args, tick) => tick == 0 ? old(args) ?? "" : "", help); return true;
                default: cmd = default; return false;
            }
        }

        static IEnumerable<string> SharedNames()
        {
            var d = AppDomain.CurrentDomain;
            lock (d)
                return d.GetData(SharedNamesKey) is List<string> names ? names.Where(n => !commands.ContainsKey(n)).ToList() : new List<string>();
        }

        // (kept for plugins that call it: Register publishes every command now)
        public static void Share(string name, Func<string[], string> run) =>
            Publish(name, (args, tick) => tick == 0 ? run(args) ?? "" : "", name + ": another plugin's command");

        static Harmony harmony;   // the plugin's, for hooks a command installs on first use

        public static void Start(Harmony h, int port = DefaultPort)
        {
            if (Active) return;
            Active = true;
            Port = port;
            harmony = h;
            TestRun.Publish(TestRun.Shared);   // other plugins' kit copies join the run (TestRun.JoinIfRunning)
            RegisterBuiltIns();
            int n = HookInput(h);
            HookMessages(h);
            HookBattleLog(h);
            SkipLogosInTestRun(h);
            HookSystemCalls(h);
            HookWorldMapTexture(h);
            thread = new Thread(Listen) { IsBackground = true, Name = "prkit-harness" };
            thread.Start();
            Kit.Info($"[harness] listening on 127.0.0.1:{Port}; {n} input checks hooked");
        }

        // The game's input checks answered by Press (Start does it; a mod's own test plan without the
        // harness's listener can call it alone). Once per process copy of the kit; -> how many hooked.
        static int inputHooked = -1;
        public static int HookInput(Harmony h)
        {
            if (inputHooked >= 0) return inputHooked;
            int n = 0;
            foreach (var m in typeof(InputListener).GetMethods(BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic)
                         .Where(m => m.ReturnType == typeof(bool)))
            {
                string name = m.Name switch
                {
                    "GetKeyDown" => nameof(KeyDown_Prefix), "GetKey" => nameof(Key_Prefix), "GetKeyUp" => nameof(KeyUp_Prefix),
                    "AnyKeyDown" => nameof(AnyDown_Prefix), "AnyKey" => nameof(Any_Prefix), "AnyKeyUp" => nameof(AnyUp_Prefix),
                    _ => null,
                };
                if (name == null) continue;
                // hook-audit: nothing in FF IV to VI calls AnyKeyUp; the family is answered whole
                try { h.Patch(m, prefix: new HarmonyMethod(typeof(Harness), name)); n++; }
                catch (Exception e) { Kit.Warn($"[harness] {m.Name} not hooked: {e.Message}"); }
            }
            inputHooked = n;
            return n;
        }

        // A key held for `hold` frames from the next frame, as the harness's "press" (after HookInput);
        // null, or the error naming the keys.
        public static string Press(string key, int hold = 3) => StartPress(new[] { "press", key, hold.ToString() }, Time.frameCount);

        // --- the network side (its own thread): a line in, the main thread's reply out ----------------

        static void Listen()
        {
            TcpListener listener;
            try
            {
                listener = new TcpListener(IPAddress.Loopback, Port);
                listener.Start();
            }
            catch (Exception e) { Kit.Warn($"[harness] can't listen on {Port}: {e.Message}"); return; }
            while (true)
            {
                TcpClient client;
                try { client = listener.AcceptTcpClient(); }
                catch (Exception e)
                {
                    Kit.Info($"[harness] accept: {e.Message}");
                    Thread.Sleep(200);
                    continue;
                }
                // each client its own thread: a second client (the runner's next batch, a quick look with
                // game_harness.py) is served at once instead of waiting in the backlog behind the first
                new Thread(() => Serve(client)) { IsBackground = true, Name = "prkit-harness-client" }.Start();
            }
        }

        static void Serve(TcpClient client)
        {
            Interlocked.Increment(ref clients);
            Touch();
            try
            {
                using (client)
                {
                    using var stream = client.GetStream();
                    using var reader = new StreamReader(stream, Encoding.UTF8);
                    using var writer = new StreamWriter(stream, new UTF8Encoding(false)) { AutoFlush = true, NewLine = "\n" };
                    string line;
                    while ((line = reader.ReadLine()) != null)
                    {
                        line = line.Trim();
                        if (line.Length == 0) continue;
                        var call = new Call { Line = line };
                        calls.Enqueue(call);
                        if (!call.Done.Wait(TimeSpan.FromSeconds(130))) call.Reply = "error: timed out";
                        writer.WriteLine((call.Reply ?? "").Replace("\n", " \\n "));
                    }
                }
            }
            catch (Exception e) { Kit.Info($"[harness] connection: {e.Message}"); }
            finally
            {
                Interlocked.Decrement(ref clients);
                Touch();
            }
        }

        // the warm game: no client and no command for IdleQuitSeconds -> the mod's own quit; Wow.exe -> at once
        static void IdleCheck()
        {
            if (IdleQuitSeconds <= 0 || idleQuitting || Volatile.Read(ref clients) > 0 || pending != null || !calls.IsEmpty) return;
            long now = Environment.TickCount64;
            string why = null;
            if (now - Interlocked.Read(ref lastActivity) > IdleQuitSeconds * 1000f) why = $"idle {IdleQuitSeconds / 60f:0.#} min with no client";
            else if (now >= wowCheckAt)
            {
                wowCheckAt = now + 10000;
                if (WowRunning()) why = "Wow.exe started (the user plays)";
            }
            if (why == null) return;
            idleQuitting = true;
            Kit.Info($"[harness] {why}: quitting");
            try
            {
                if (commands.TryGetValue("quit", out var q)) q.Run(new string[0], 0);
                else TestRun.Quit(why);
            }
            catch (Exception e)
            {
                Kit.Warn($"[harness] quit: {e.Message}");
                Application.Quit();
            }
        }

        static bool WowRunning()
        {
            try
            {
                var ps = System.Diagnostics.Process.GetProcessesByName("Wow");
                foreach (var p in ps) p.Dispose();
                return ps.Length > 0;
            }
            catch (Exception) { return false; }
        }

        // --- the main thread: one command at a time (TestRun.Update calls this) -----------------------

        public static void Update()
        {
            if (!Active) return;
#if PRKIT_PORTS
            Events.SnesEventRunner.Update();
#endif
            KeepResolution();
            IdleCheck();
            MeasureClock();
            KeepAliveTick();
            HarnessTasks.Tick();
            CloseLeftBox();
#if FF4_BUILD || FF5_BUILD || FF6_BUILD
            HarnessFights.Update();
#endif
            FilmTick();
            int f = Time.frameCount;
            if (pending != null)
            {
                if (pending.Handler != null)
                {
                    Step(pending, f);
                    if (pending != null) return;
                }
                else
                {
                    if (f < quietUntil || f < waitUntil) return;
                    Answer(pending, pending.Line.StartsWith("wait", StringComparison.OrdinalIgnoreCase) ? $"waited (frame {f})" : $"pressed (frame {f})");
                    pending = null;
                    // a wait during a `hold` leaves the key down until the hold's own end
                    if (f >= pressUntil) pressKey = IntPtr.Zero;
                }
            }
            while (pending == null && calls.TryDequeue(out var c))
            {
                c.Args = c.Line.Split(new[] { ' ' }, StringSplitOptions.RemoveEmptyEntries);
                c.Since = Time.realtimeSinceStartup;
                var name = c.Args[0].ToLowerInvariant();
                if (name == "press" && BattleOpening())
                {
                    // a press in a battle's opening reaches the field too (a mod's dream-fight door runs pressed action while
                    // the battle opened and stalled; runs that only waited played): held until Play like other commands
                    c.Handler = (args, tick) =>
                    {
                        if (BattleOpening() && Time.realtimeSinceStartup - c.Since < 60f) return null;
                        string err = StartPress(c.Args, Time.frameCount);
                        if (err != null) return err;
                        c.Handler = null;   // from here the press runs as any other (Pump's press branch answers it)
                        return null;
                    };
                    pending = c;
                    Step(c, f);
                    continue;
                }
                if (name == "press" || name == "wait")
                {
                    string err = name == "press" ? StartPress(c.Args, f) : StartWait(c.Args, f);
                    if (err != null) Answer(c, err);
                    else pending = c;
                    continue;
                }
                if (!commands.TryGetValue(name, out var cmd) && !SharedCommand(name, out cmd))
                {
                    Answer(c, $"error: unknown command '{c.Args[0]}' (help lists them)");
                    continue;
                }
                c.Handler = SafeInOpening.Contains(name) ? cmd.Run : AfterOpening(c, cmd.Run);
                pending = c;
                Step(c, f);
            }
        }

        // A battle's opening (set-up phases and the Preemptive!/Back attack! messages) isn't a place for commands: in
        // two tests (2026-11-21, a mod's battle 72 and a mod's dream fight) commands run in it (shot, damage and steal
        // simulations, enemy HP) and by the preemptive message the field's map script held the script slot in place of
        // the battle's own, so the battle never left its opening. Runs that waited for Play went through. So a command
        // sent then waits for the battle's Play phase (60 s at most), except the read-only ones below.
        static readonly HashSet<string> SafeInOpening = new HashSet<string> { "ping", "help", "state", "log", "aistat", "quit" };

        static Handler AfterOpening(Call c, Handler run)
        {
            int startedAt = -1;
            return (args, tick) =>
            {
                if (startedAt < 0)
                {
                    if (BattleOpening() && Time.realtimeSinceStartup - c.Since < 60f) return null;
                    startedAt = tick;
                }
                return run(args, tick - startedAt);
            };
        }

        // a battle in its set-up phases or opening messages (the phases tools/test_batch.py waits out too)
        internal static bool BattleOpening()
        {
            if (!InBattle || StaleBattle()) return false;
            try
            {
                var phase = Object.FindObjectOfType<BattleController>()?.stateMachine?.Current.ToString() ?? "";
                return phase == "None" || phase == "CreateObj" || phase.StartsWith("Init", StringComparison.Ordinal) ||
                       phase.StartsWith("Load", StringComparison.Ordinal) || phase.StartsWith("Start", StringComparison.Ordinal) ||
                       phase.EndsWith("Mes", StringComparison.Ordinal);
            }
            catch (Exception) { return false; }
        }

        static void Step(Call c, int frame)
        {
            string reply;
            try { reply = c.Handler(c.Args.Skip(1).ToArray(), c.Tick++); }
            catch (Exception e) { reply = $"error: {e.GetType().Name}: {e.Message}"; }
            if (reply == null && Time.realtimeSinceStartup - c.Since > 120) reply = "error: no answer in 120 s";
            if (reply == null) return;
            Answer(c, reply);
            if (pending == c) pending = null;
        }

        static void Answer(Call c, string text)
        {
            c.Reply = text;
            Touch();
            c.Done.Set();
        }

        // a key held from the next frame for that many frames, as the "hold" command does (for a kit command's own
        // input: HarnessFixture's pace); null, or an error
        internal static string HoldKey(string key, int frames) =>
            StartPress(new[] { "hold", key, frames.ToString() }, Time.frameCount);

        static string StartPress(string[] parts, int frame)
        {
            // "cancel+right": up to three keys at once
            var names = parts.Length < 2 ? new[] { "" } : parts[1].Split('+');
            if (names.Length > 3 || names.Any(x => !KeyNames.All.ContainsKey(x)))
                return $"error: keys are {string.Join(" ", KeyNames.All.Keys)}, or up to three of them as KEY+KEY";
            int hold = parts.Length > 2 && int.TryParse(parts[2], out var hv) ? Math.Max(1, hv) : 3;
            pressKey = KeyNames.All[names[0]]().Pointer;
            pressWith = names.Skip(1).Select(x => KeyNames.All[x]().Pointer).ToArray();
            pressFrom = frame + 1;
            pressUntil = pressFrom + hold;
            quietUntil = pressUntil + 3;
            waitUntil = 0;
            return null;
        }

        static string StartWait(string[] parts, int frame)
        {
            int n = parts.Length > 1 && int.TryParse(parts[1], out var wv) ? Math.Max(1, wv) : 30;
            waitUntil = frame + n;
            quietUntil = 0;
            // a `hold` under way stays held through the wait (12-11: a world map walk's frames, shot between waits)
            if (frame >= pressUntil) pressKey = IntPtr.Zero;
            return null;
        }

        // --- built-in commands (each its own method: one a game lacks a type for fails alone) ---------

        static void RegisterBuiltIns()
        {
            void Add(string name, Func<string[], string> run, string help)
            {
                if (!commands.ContainsKey(name)) Register(name, run, help);   // a mod's own wins
            }
            void AddTick(string name, Handler run, string help)
            {
                if (!commands.ContainsKey(name)) Register(name, run, help);
            }
            Add("ping", _ => "pong", "ping: pong");
            Add("help", _ =>
            {
                var others = SharedNames().ToList();
                return "press <key> [hold] | wait <frames> | " + string.Join(" | ", commands.Values.Select(c => c.Help)) +
                       (others.Count > 0 ? " | other plugins' commands: " + string.Join(", ", others) : "");
            }, "help: this list");
            Add("resolution", Resolution, "resolution <width> <height>: the game's screen size (headless test runs only; " +
                "the Steam Deck's is 1280 800), kept for the run: a size the game sets from its own config is undone");
            Add("hold", a =>
            {
                var error = StartPress(new[] { "hold" }.Concat(a).ToArray(), Time.frameCount);
                return error ?? $"holding {a[0]} for {pressUntil - pressFrom} frames";
            }, "hold <key>[+<key>] <frames>: start a timed key hold and allow other commands while the key is down");
            Add("state", _ => State(), "state: scene, map, battle, script");
            Add("naming", NamingWindow.Drive, "naming [NAME]: the window that names a character: whether it is open, or NAME entered in it (then `press action`)");
            Add("uirect", HarnessUiText.Rects, "uirect <regex>: the UI objects whose path or text matches, hidden ones too: on or off, place and size, text");
            Add("uitext", HarnessUiText.Read, "uitext [regex]: the text on screen, a line of the screen each, top to bottom (> where a menu cursor points)");
#if FF6_BUILD
            Add("eventstate", Ff6.HarnessStory.ReadEventState,
                "eventstate [CATEGORY:INDEX|item:CONTENT_ID ...]: read the active party, gil, flags and item counts");
            Add("veldtwalk", Ff6.HarnessStory.VeldtWalk, "veldtwalk: one step on the Veldt (the world map's Veldt ground, found by the game's " +
                "own cell attribute): the party is put on it if it isn't there, then walks one cell, so a repeat draws a Veldt fight");
#endif
#if FF4_BUILD || FF5_BUILD || FF6_BUILD
            Add("skipmoves", InterpreterCores.SkipMoves, "skipmoves [hidden|all|off]: a scene's puppet walk or one-shot animation " +
                "(Move/MoveTo/PlayAnim) ends at once: hidden = only a hidden entity's, all = every one; each skip is logged");
#endif
            Add("fieldmaps", _ => FieldMaps.Report(), "fieldmaps: the kit's cached field lookup against FindObjectOfType<FieldMap>, and each one's time");
            Add("fieldtasks", HarnessTasks.Read, "fieldtasks: what the field is waiting for: the main game's running tasks (a map change's steps), each coroutine at its step");
            Add("rosterstate", _ => SaveRoster.Report(), "rosterstate: field and owned roster readiness with the save restore revision");
            Add("skipmsg", a =>
            {
                SkipMessages = a.Length > 0 && a[0].Equals("on", StringComparison.OrdinalIgnoreCase);
                return $"messages {(SkipMessages ? "skipped" : "shown")}";
            }, "skipmsg on|off: scripts' message boxes complete at once");
            Add("scriptmessages", a =>
            {
                if (a.Length != 1 || (a[0] != "on" && a[0] != "off"))
                    return "error: scriptmessages on|off";
                logScriptMessages = a[0] == "on";
                return "script message log: " + a[0];
            }, "scriptmessages on|off: log message keys seen by skipmsg");
            AddTick("newgame", NewGame, "newgame: New Game on the title screen, chosen again every 1.5 s until the title takes it " +
                    "(it ignores it during its intro); a party window of the title's own (names, classes) gets its suggested names and is " +
                    "started; answers once the title window is gone (100 s at most). It goes through the title's menu, as a player does. " +
                    "after <frames>: waits for the title window, then that many frames, before it asks");
            AddTick("title", Title, "title: back to the title screen (MainGame.GotoTitle, the game's own way back; time scale 1); " +
                    "answers once the title window is up (60 s at most). Not in battle");
            Add("extras", Extras, "extras sound|bestiary|gallery: that page of the title's Extras, by the title's own way there (the title " +
                "takes no `press` before its menu is up). `title` or `press cancel` goes back");
            Add("fast", Fast, "fast on|off: a test run's quick game: Active battles, the fastest battle speed and battle " +
                "messages, no frame-rate cap; off puts the earlier values back (nothing is saved: a test run blocks saves)");
            Add("idle", a =>
            {
                if (a.Length > 0 && float.TryParse(a[0], System.Globalization.NumberStyles.Float, System.Globalization.CultureInfo.InvariantCulture, out var m) && m >= 0)
                    IdleQuitSeconds = m * 60f;
                Touch();
                return IdleQuitSeconds > 0 ? $"idle quit after {IdleQuitSeconds / 60f:0.#} min with no client (or when Wow.exe starts)" : "idle quit off";
            }, "idle <minutes>: quit after that many minutes with no client and no command, or when Wow.exe starts then (0: off)");
            Add("slots", _ => Slots(), "slots: the save slots (read only)");
            AddTick("load", Load, "load [slot|party] [goto]: the latest save, a slot, or the newest with 3+ in its party (at the title the title's load; goto: the in-game load)");
            Add("save", Save, "save <slot>: the game's own save of the field as it is, into a slot (only in a run with writesaves=1, in its savesandbox)");
            AddTick("warp", Warp, "warp <map> [point] [nofade]: to a map's entrance, as ChangeMap does (nofade: EventGotoMap's skipFade), " +
                                  "once the field has settled (no script or map change on its way; 20 s at most)");
            AddTick("mapload", MapLoad, "mapload [pump] [seconds]: whether the map load (MapLoadProcessor) has finished, and the field's state; " +
                                        "pump: run its tasks every frame until it finishes and the field leaves ChangeMap (30 s at most)");
            Add("script", RunScript, "script <name>: an event script of the current map");
            Add("speed", a =>
            {
                if (a.Length > 0 && float.TryParse(a[0], System.Globalization.NumberStyles.Float, System.Globalization.CultureInfo.InvariantCulture, out var x) && x > 0 && x <= 100)
                    Time.timeScale = x;
                return $"time scale {Time.timeScale}";
            }, "speed [x]: the game's time scale (Unity's Time.timeScale, 1 = normal; a long scene or the opening goes faster)");
            Add("turbo", Turbo, "turbo [on [k] | k | off]: the frame clock (a headless run's frame skip): every frame advances exactly k/60 s " +
                "of game time (Unity's Time.captureDeltaTime; k 1-10, default 1; with speed x, x*k/60 of scaled time) and the " +
                "frame cap is off, so the game runs as fast as the CPU allows. No argument: on or off, and the measured clock. " +
                "Never for timing checks");
            HarnessHookTime.Register();
            HarnessSounds.Register();
            HarnessUnityErrors.Register();
            HarnessTaskTree.Register();
#if PRKIT_PORTS
            HarnessSaves.Register();
#endif
#if FF4_BUILD || FF5_BUILD || FF6_BUILD
            HarnessAtb.Register();
            HarnessFixture.Register();
            HarnessPicture.Register();
            HarnessFights.Register();
            WeaponProcProbe.Register();
#endif
#if FF4_BUILD || FF5_BUILD
            BattleProbes.Register();   // (an FF VI plugin asks for them: Ff6.HarnessBattle)
#endif
            Add("autobattle", a => a.Length > 0 && a[0] == "off" ? AutoBattleOff() : AutoBattle(), "autobattle [off]: this battle in Active mode on " +
                "auto battle (a headless battle in Wait mode waits for party menus nobody answers); the monsters keep their HP. off: the " +
                "party's menus again (the battle mode stays)");
            Add("clock", _ => ClockText(), "clock: frames a second and game seconds per real second, measured over the last 2 s, and the longest frame since the last clock (a hitch)");
            AddTick("battle", (a, t) =>
            {
                var r = BattleTick(a, t);
#if FF6_BUILD
                if (r != null && openingAsked != null)
                {
                    // answered: say which opening the battle got; a forced opening no battle took is dropped
                    if (!r.StartsWith("error", StringComparison.Ordinal))
                    {
                        string got = BattlePlugManager.Instance()?.BattlePopPlug?.fixedPreeMptiveState.ToString() ?? "?";
                        r += $"; opening {got} (asked {openingAsked}, by {Ff6.BattleOpening.TypeDecidedBy})";
                    }
                    forcedOpening = int.MinValue;
                    openingAsked = null;
                }
#endif
                return r;
            }, "battle <party> [normal|preemptive|back|side|ambush]: a real battle with any monster " +
                "party, as EncountBoss (FF VI: the opening forced, not rolled); answers once the " +
                "battle's own script (sc_b_...) runs, or an error if none does (the game would call that battle won at once)");
            Add("encount", Encount, "encount <party>: a random-encounter style battle");
            Add("randomfights", a =>
            {
                var cheats = UserDataManager.Instance()?.CheatSettingsData;
                if (cheats == null) return "error: no game loaded";
                // (the client sets the saved setting and the switch the field reads; the setting alone does nothing)
                if (a.Length == 1) CheatSettingsClient.Instance().SetIsEnableEncount(a[0] == "on");
                return $"randomfights: {(cheats.IsEnableEncount ? "on" : "off")}";
            }, "randomfights [on|off]: the game's own switch for random battles (its Boost menu), for a case that walks to a scene; a loaded save brings its own");
            Add("log", _ => TakeLog(), "log: battle actions since the last log");
            Add("keepalive", KeepAlive, "keepalive [on|fit|off]: every living party member's HP and MP held at full in every battle; fit: the " +
                "fallen stand up again too, and what stops a member acting is cured, so a fight takes as long as the monsters' own HP does " +
                "(any game; a sweep's fight ends by its finish step, not by a wipe); no args: the setting");
#if !FF6_BUILD
            // FF VI's endfight is the AI host's (Ff6/HarnessBattle); elsewhere the game's own KO condition
            Add("endfight", _ => EndFight(), "endfight: every enemy left is knocked out (HP 0 and the KO condition), so the battle ends");
#endif
#if PRKIT_PORTS
            if (!commands.ContainsKey("snesev")) Events.SnesEventRunner.Register();
#endif
            Add("enemyhp", EnemyHp, "enemyhp <hp> [unique]: set the battle's enemies' HP (one by its unique id), so a real hit finishes them");
            Register("shot", Shot, "shot <file.png> [width [height]] [layers] [world]: the game's picture to a PNG, drawn from its cameras, and a plugin's own screen over it " +
                "('layers': each off-screen layer too; 'world': no canvases, only what the cameras that are on see) (a windowless run with graphics: probe_headless.ps1 -Graphics)");
            Add("film", Film, "film <count> <every> <sheet.png> [width] [when|each <regex>] | film end: count pictures, one each `every` frames, on one sheet " +
                "(10 across): from now, or from the battle log line that matches (when), or one after each line that matches (each); end: the sheet with what it has. No arguments: how far it is (\"filmed\" once written)");
            Add("fadeinfo", _ => FadeInfo(), "fadeinfo: the screen fade a script waits for (its picture, colour, alpha, canvas)");
            Add("shotinfo", _ => ShotInfo(), "shotinfo: the screen, every camera (target, viewport), image showing a texture and root canvas (mode, camera): what shot draws");
            Add("quit", _ => { TestRun.Quit("harness: quit"); return "quitting"; }, "quit: end the run");
        }

        // newgame: the title's own New Game command (TitleWindowController.SetCommand, as a mod's own tests and probes
        // choose it), asked again every 1.5 s while the title stays up (during its intro it's ignored: the test
        // runner used to wait a fixed 25 s first) and not while its state machine already says NewGame; the
        // reply comes once the title window is gone (2026-11-20: the runner's boot polls instead of sleeping)
        static int ngTries;
        static int ngTitle;
        static float ngStart, ngLast, ngNewSince = -1f;

        static string NewGame(string[] a, int tick)
        {
            var tw = Object.FindObjectOfType<Last.UI.KeyInput.TitleWindowController>();
            float now = Time.realtimeSinceStartup;
            if (tick == 0)
            {
                ngTries = 0;
                ngTitle = -1;
                ngStart = now;
                ngLast = -100f;
                ngNewSince = -1f;
                ngPartyStep = null;
                ngPartyLast = -100f;
                ngPartyTries = 0;
            }
            int after = a.Length == 2 && a[0] == "after" && int.TryParse(a[1], out var frames) ? frames : 0;
            if (tw == null)
            {
                if (ngTries == 0) return after == 0 || now - ngStart > 60f ? "error: no title window" : null;
                HarnessTasks.Expect("newgame");
                return $"new game chosen (the title took it: {ngTries} {(ngTries == 1 ? "try" : "tries")}, {now - ngStart:0.0} s)";
            }
            if (ngTitle < 0) ngTitle = Time.frameCount;
            if (Time.frameCount - ngTitle < after) { ngStart = now; return null; }
            if (!HarnessTitle.AtMenu(tw)) return HarnessTitle.WhyNot(tw, now - ngStart);
            string st = TitleState(tw);
            // The idle title's state is None throughout; a New Game asked in its first seconds (its intro) leaves the
            // state at NewGame with the title still up, ignored (live, 2026-11-20: "2 tries, 75.1 s", the second when
            // the attract demo reset the state ~74 s after the title). So again every 1.5 s, and also when it has said
            // NewGame for 4 s with the title still up. (tools/test_batch.py asks 12 s after the title appears.)
            if (st == "NewGame" && ngNewSince < 0) ngNewSince = now;
            if (st != "NewGame") ngNewSince = -1f;
            bool stuck = st == "NewGame" && now - ngNewSince >= 4f;
            // a title whose New Game opens a party window of its own (names, and classes in some games) stays up
            // behind it: the party is named and started there, through that window's own calls
            if (stuck && NewPartyWindow(tw) is object party)
            {
                string err = NameNewParty(party, now);
                if (err != null) return err;
            }
            else if ((st != "NewGame" || stuck) && now - ngLast >= 1.5f)
            {
                var set = typeof(Last.UI.KeyInput.TitleWindowController).GetMethod("SetCommand",
                    BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic);
                if (set == null) return "error: no TitleWindowController.SetCommand";
                var ps = set.GetParameters();
                // previousState by name: the enum's numbers differ between the games (some have AndroidLvl and
                // Infomation before Select), and 2 is Select only where they don't
                var prevType = ps[1].ParameterType;
                object prev = Enum.IsDefined(prevType, "Select") ? Enum.Parse(prevType, "Select") : Enum.ToObject(prevType, 2);
                // asked in the title's first frames, a game's New Game window can throw while opening; the title has
                // still changed state, and the next tries carry on from there (the log line names no exception type:
                // test batches fail on that word)
                try { set.Invoke(tw, new object[] { Last.Defaine.TitleCommandId.NewGame, prev, false, true }); }
                catch (TargetInvocationException) { Kit.Info("[harness] newgame: the title's New Game call threw while its window opened; going on from the title's state"); }
                ngTries++;
                ngLast = now;
            }
            if (now - ngStart > 100f) return $"error: the title didn't take New Game ({ngTries} tries, title state {st}" +
                (ngPartyStep != null ? $", party window: {ngPartyStep}" : "") + ")";
            return null;
        }

        // The title's New Game window (TitleWindowController.newGameController) as its own game's type, when it is up
        // and holds a party to name (a SelectedDataList); null for a window without one, so a title that leaves by
        // itself never gets here.
        static object NewPartyWindow(Last.UI.KeyInput.TitleWindowController tw)
        {
            try
            {
                var baseWin = tw.newGameController;
                if (baseWin == null || !baseWin.gameObject.activeInHierarchy) return null;
                var type = typeof(Last.UI.KeyInput.TitleWindowController).Assembly.GetType(baseWin.GetIl2CppType().FullName);
                if (type?.GetProperty("SelectedDataList") == null || type.GetProperty("stateMachine") == null) return null;
                return Activator.CreateInstance(type, baseWin.Pointer);
            }
            catch (Exception e)
            {
                Kit.Info($"[harness] newgame: party window: {e.InnerException?.Message ?? e.Message}");
                return null;
            }
        }

        static string ngPartyStep;
        static int ngPartyTries;
        static float ngPartyLast = -100f;

        // A party window's own way through: every unnamed member gets the window's first suggested name for them
        // (GetAutoName(GetStartIndex(their status id)), what its "Suggested Names" key fills in), classes stay as the
        // window chose them, then its start popup, answered with the popup's own positive action. A step every 1 s
        // (each state change runs the window's own exit/init calls in between); the title leaving ends it.
        static string NameNewParty(object win, float now)
        {
            if (now - ngPartyLast < 1f) return null;
            ngPartyLast = now;
            var t = win.GetType();
            const BindingFlags all = BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic;
            try
            {
                var sm = t.GetProperty("stateMachine").GetValue(win);
                var stateType = t.GetNestedType("State");
                string ws = sm.GetType().GetProperty("Current").GetValue(sm).ToString();
                var change = sm.GetType().GetMethod("Change");
                if (stateType == null || change == null || !Enum.IsDefined(stateType, "StartPopup"))
                    return $"error: the party window ({t.FullName}) has no StartPopup state to start from";
                if (ws == "StartPopup")
                {
                    // the popup the window opened for the start question: its positive answer
                    object popup = t.GetProperty("isCommonPopup")?.GetValue(win) is true
                        ? t.GetProperty("commonPopup")?.GetValue(win)
                        : t.GetProperty("popup")?.GetValue(win);
                    var yes = popup?.GetType().GetProperty("OnPositiveAction")?.GetValue(popup) as Il2CppSystem.Action;
                    if (yes == null) { ngPartyStep = "start popup without a positive action"; return null; }
                    ngPartyStep = "start popup answered";
                    Kit.Info("[harness] newgame: party window: start popup answered");
                    yes.Invoke();
                    return null;
                }
                if (ws == "StartWait") { ngPartyStep = "starting"; return null; }
                var list = t.GetProperty("SelectedDataList").GetValue(win) as Il2CppSystem.Collections.Generic.List<Last.Data.NewGameSelectData>;
                if (list == null || list.Count == 0) { ngPartyStep = $"state {ws}, no party yet"; return null; }
                var autoName = t.GetMethod("GetAutoName", all);
                var startIndex = t.GetMethod("GetStartIndex", all);
                var nextIndex = t.GetMethod("GetNextAutoNameIndex", all);
                var names = new List<string>();
                var used = new HashSet<string>();
                for (int i = 0; i < list.Count; i++)
                    if (!string.IsNullOrEmpty(list[i].CharacterName)) used.Add(list[i].CharacterName);
                for (int i = 0; i < list.Count; i++)
                {
                    var d = list[i];
                    if (string.IsNullOrEmpty(d.CharacterName))
                    {
                        string name = null;
                        try
                        {
                            // the member's first suggestion, or the next one not taken yet
                            int at = startIndex != null ? (int)startIndex.Invoke(win, new object[] { d.CharacterStatusId }) : 0;
                            name = autoName?.Invoke(win, new object[] { at }) as string;
                            for (int n = 0; n < 32 && nextIndex != null && name != null && used.Contains(name); n++)
                            {
                                at = (int)nextIndex.Invoke(win, new object[] { at });
                                name = autoName.Invoke(win, new object[] { at }) as string;
                            }
                        }
                        catch (Exception e) { Kit.Info($"[harness] newgame: suggested name {i}: {e.InnerException?.Message ?? e.Message}"); }
                        d.CharacterName = string.IsNullOrEmpty(name) || used.Contains(name) ? $"Test{i + 1}" : name;
                        used.Add(d.CharacterName);
                    }
                    names.Add($"{d.CharacterName}/{d.CharacterStatusId}");
                }
                try { t.GetMethod("CharacterContentUpdate", all)?.Invoke(win, null); }
                catch (Exception e) { Kit.Info($"[harness] newgame: CharacterContentUpdate: {e.InnerException?.Message ?? e.Message}"); }
                // the window's own state change (SetNextState) where it has one, the bare state machine's otherwise
                var startPopup = Enum.Parse(stateType, "StartPopup");
                var setNext = t.GetMethod("SetNextState", all);
                if (setNext != null && ngPartyTries % 2 == 0) setNext.Invoke(win, new[] { startPopup });
                else change.Invoke(sm, new[] { startPopup });
                ngPartyTries++;
                ngPartyStep = $"named from {ws}: {string.Join(", ", names)}; now {sm.GetType().GetProperty("Current").GetValue(sm)} ({ngPartyTries} tries)";
                Kit.Info($"[harness] newgame: party window: {ngPartyStep}");
                return null;
            }
            catch (Exception e)
            {
                ngPartyStep = "error " + (e.InnerException?.Message ?? e.Message);
                Kit.Info($"[harness] newgame: party window: {ngPartyStep}");
                return null;
            }
        }

        // the title window's state (its StateMachine<State>.Current: Select, NewGame, ...), by reflection: the same
        // in every PR's interop, or "?"
        internal static string TitleState(Object tw)
        {
            try
            {
                var sm = tw?.GetType().GetProperty("stateMachine")?.GetValue(tw);
                return sm?.GetType().GetProperty("Current")?.GetValue(sm)?.ToString() ?? "?";
            }
            catch (Exception) { return "?"; }
        }

        // title: MainGame.GotoTitle (the game's own way back to the title), then wait for the title window. A warm
        // game's next request starts a fresh New Game from there instead of a whole new launch.
        // The field's own way is its sub-scene state GotoTitle (SubSceneManagerMainGame.State, through
        // MainGame.ChangeState), behind a fade-out; MainGame.GotoTitle() called alone did nothing in 60 s (live,
        // 2026-11-20). So: the screen faded out (as the title's Load window does, ModSaves.LoadAtTitle), the state
        // change, and GotoTitle() itself 15 s later if the title isn't up by then.
        static float titleAsked;
        static bool titleDirect;

        static string Title(string[] a, int tick)
        {
            float now = Time.realtimeSinceStartup;
            var tw = Object.FindObjectOfType<Last.UI.KeyInput.TitleWindowController>();
            var mg = Object.FindObjectOfType<MainGame>();
            if (tick == 0)
            {
                if (tw != null) return "title window up already";
                if (InBattle && !StaleBattle()) return "error: in battle (end it first)";
                if (mg == null) return "error: no MainGame";
                Time.timeScale = 1f;
                titleAsked = now;
                titleDirect = false;
                try { Il2CppSystem.Fade.FadeManager.Instance?.FadeOut(0.3f, new Color(0, 0, 0, 1)); }
                catch (Exception e) { Kit.Info($"[harness] title: fade: {e.Message}"); }
                var change = typeof(MainGame).GetMethods(BindingFlags.Instance | BindingFlags.Public)
                    .FirstOrDefault(m => m.Name == "ChangeState" && m.GetParameters().Length >= 1 && m.GetParameters()[0].ParameterType.IsEnum);
                if (change != null)
                {
                    var ps = change.GetParameters();
                    var args = new object[ps.Length];
                    args[0] = Enum.Parse(ps[0].ParameterType, "GotoTitle");
                    for (int i = 1; i < ps.Length; i++) args[i] = ps[i].HasDefaultValue ? ps[i].DefaultValue : null;
                    try { change.Invoke(mg, args); }
                    catch (Exception e) { Kit.Info($"[harness] title: ChangeState(GotoTitle): {e.InnerException?.Message ?? e.Message}"); titleDirect = true; }
                }
                else titleDirect = true;
                if (!titleDirect) return null;
            }
            if (tw != null) return $"back at the title ({now - titleAsked:0.0} s{(titleDirect ? ", GotoTitle()" : "")})";
            if (!titleDirect && now - titleAsked > 15f || titleDirect && tick == 0)
            {
                titleDirect = true;
                var go = typeof(MainGame).GetMethod("GotoTitle", BindingFlags.Instance | BindingFlags.Public, null, Type.EmptyTypes, null);
                if (mg != null && go != null) go.Invoke(mg, null);
            }
            if (now - titleAsked > 60f) return "error: no title window 60 s after the field's GotoTitle";
            return null;
        }

        static string Extras(string[] a)
        {
            var go = Object.FindObjectOfType<Last.UI.KeyInput.TitleWindowController>()?.TitleAccessor;
            if (go == null) return "error: no title window";
            switch (a.Length == 1 ? a[0] : "")
            {
                case "sound": go.GotoSoundPlayer(); break;
                case "bestiary": go.GotoPictureBook(); break;
                case "gallery": go.GotoGallery(); break;
                default: return "error: extras sound|bestiary|gallery";
            }
            return $"extras: {a[0]}";
        }

        static string Slots()
        {
            var mgr = SaveSlotManager.Instance();
            var list = mgr?.SaveSlotDataList;
            if (list == null) return "error: no slot list";
            var outs = new List<string>();
            foreach (var sd in list) AddSlot(sd);
            AddSlot(mgr.AutoSlot);
            AddSlot(mgr.SuspendedSlot);
            return outs.Count == 0 ? "no saves" : string.Join(" | ", outs);

            void AddSlot(SaveSlotData sd)
            {
                if (sd == null || string.IsNullOrEmpty(sd.TimeStamp)) return;
                var who = new List<string>();
                if (sd.PartyList != null) foreach (var pc in sd.PartyList) if (pc != null) who.Add($"{pc.Name} {pc.Parameter?.BaseLevel}");
                outs.Add($"{sd.Id}: {sd.TimeStamp} {sd.CurrentArea}/{sd.CurrentLocation} [{string.Join(", ", who)}]");
            }
        }

        static float loadAsked;

        static string Load(string[] a, int tick)
        {
            var tw = Object.FindObjectOfType<Last.UI.KeyInput.TitleWindowController>();
            if (tick == 0) loadAsked = Time.realtimeSinceStartup;
            bool atTitle = tw != null && !a.Contains("goto");
            if (atTitle && !HarnessTitle.AtMenu(tw)) return HarnessTitle.WhyNot(tw, Time.realtimeSinceStartup - loadAsked);
            // read only: the run's saves are blocked
            // "load [slot|party] [goto]": a slot, the newest save with 3+ in its party, or the latest save;
            // at the title the title's own load (ModSaves.LoadAtTitle: its fade-out was the missing step that
            // left every headless title load stalled until 2026-11-20), on the field (or "goto") the in-game load
            var mgr = SaveSlotManager.Instance();
            if (mgr == null) return "error: no save manager";
            SaveSlotData slot = null;
            if (a.Length > 0 && int.TryParse(a[0], out var sid))
            {
                if (mgr.AutoSlot?.Id == sid) slot = mgr.AutoSlot;
                else if (mgr.SuspendedSlot?.Id == sid) slot = mgr.SuspendedSlot;
                else slot = mgr.GetTargetSaveSlotData(sid);
            }
            else if (a.Length > 0 && a[0] == "party")
            {
                slot = ModSaves.NewestWithParty(3);
                if (slot == null) return "error: no save with 3+ in its party";
            }
            else slot = mgr.GetLatestSaveSlotData(false, false);
            if (slot == null) return "error: no such save";
            if (!atTitle)
            {
                mgr.GotoLoadSaveData(slot);   // on the field: the in-game load
                return $"loading save {slot.Id} ({slot.TimeStamp}) on the field";
            }
            var why = ModSaves.LoadAtTitle(slot);
            if (why == null) HarnessTasks.Expect("load");
            return why == null ? $"loading save {slot.Id} ({slot.TimeStamp}) from the title" : $"error: {why}";
        }

        static string Save(string[] a)
        {
            if (!TestRun.WritesSaves) return "error: this run writes no saves (savesandbox=DIR writesaves=1)";
            if (a.Length != 1 || !int.TryParse(a[0], out int slot) || slot < 1 || slot > 22) return "error: save <slot 1-22>";
            if (FieldBusy() is { } busy) return "error: " + busy;
            var mgr = SaveSlotManager.Instance();
            if (mgr == null) return "error: no save manager";
            TestRun.LiftOtherBlocks();
            mgr.Save(slot, null, false);
            var sd = slot == 21 ? mgr.AutoSlot : slot == 22 ? mgr.SuspendedSlot : mgr.GetTargetSaveSlotData(slot);
            return $"saved slot {slot}: {sd?.TimeStamp} {sd?.CurrentArea}/{sd?.CurrentLocation}, map {ModSaves.MapId(sd)}";
        }

        // warp, polled: the game's own map change first. A warp sent while one is on its way (a script's ChangeMap after
        // its last line: a mod's New Game opening, sc_e_0001's ChangeMap 3, warped at the hand-off) raced it, and the
        // game's change never finished (a QA run, 2026-11-21); runs that waited reached map 3. So the warp waits while a map
        // change is in flight (no battle, a field map, the sub-scene not ChangeMap / FieldReady / Init, for 0.1 s; see
        // FieldBusy: a running event doesn't wait); after 20 s it warps anyway and says what was still going on.
        static float warpAsked, warpSettled;
        static int warpSettledFrame;

        static string Warp(string[] a, int tick)
        {
            int map = a.Length > 0 && int.TryParse(a[0], out var mv) ? mv : -1;
            int point = a.Length > 1 && int.TryParse(a[1], out var pv) ? pv : 1;
            // nofade: no fade out/in. A warp from the harness has no event around it to finish a fade; in a graphics run
            // (a mod's dream test, PC 2026-11-21) the field stayed without player control after one, and scripts were refused
            bool skipFade = a.Any(x => x.Equals("nofade", StringComparison.OrdinalIgnoreCase));
            float now = Time.realtimeSinceStartup;
            if (tick == 0) { warpAsked = now; warpSettled = -1; }
            var busy = FieldBusy();
            string note = "";
            if (busy != null)
            {
                warpSettled = -1;
                if (now - warpAsked < 20f) return null;
                note = $" (the field hadn't settled in 20 s: {busy})";
            }
            else
            {
                if (warpSettled < 0) (warpSettled, warpSettledFrame) = (now, Time.frameCount);
                // some frames too: right after a battle the field shows before it has taken its people and script back,
                // and a map change then throws in the game's own code
                if (now - warpSettled < 0.1f || Time.frameCount - warpSettledFrame < 10) return null;
            }
            if (WarpNow(map, point, skipFade) is { } failed) return "error: " + failed;
            float waited = now - warpAsked;
            return $"warping to map {map} point {point}{(skipFade ? " (no fade)" : "")}" +
                   (note != "" ? note : waited > 0.4f ? $" (after {waited:0.0} s for the field to settle)" : "");
        }

        // the warp itself, at once (the walker waits for the field itself): null, or why not
        internal static string WarpNow(int map, int point, bool skipFade = true)
        {
            var ep = Object.FindObjectOfType<MainGame>()?.eventProcedure;
            if (ep == null || map < 0) return "no event procedure or map";
            var ld = new LoadData();
            ld.NextMapData(map, point, (ViewType)0);
            ep.EventGotoMap(ld, skipFade, false);
            return null;
        }

        static float mapLoadAsked;

        // the field's map load: a load that stalls leaves the field in ChangeMap (a probe for the title's load of a save)
        static string MapLoad(string[] a, int tick)
        {
            bool pump = a.Any(x => x.Equals("pump", StringComparison.OrdinalIgnoreCase));
            float secs = a.Select(x => float.TryParse(x, System.Globalization.NumberStyles.Float, System.Globalization.CultureInfo.InvariantCulture, out var v) ? v : -1f)
                          .FirstOrDefault(v => v > 0);
            if (secs <= 0) secs = 30f;
            float now = Time.realtimeSinceStartup;
            if (tick == 0) mapLoadAsked = now;
            var mlp = Last.Map.MapLoadProcessor.Instance;
            bool fin = mlp == null || mlp.IsFinished();
            var st = FieldState();
            string tasks = "";
            try
            {
                var tm = mlp?.taskMachine;
                if (tm != null && !fin)
                {
                    var names = new List<string>();
                    foreach (var t in tm.runningTaskList) names.Add(t == null ? "?" : new Il2CppSystem.Object(t.Pointer).GetIl2CppType().Name);
                    tasks = $" ({tm.GetRunningTaskCount()} tasks: {string.Join(", ", names)})";
                }
            }
            catch (Exception e) { tasks = $" (tasks: {e.Message})"; }
            string desc = $"map load {(mlp == null ? "none" : fin ? "finished" : "running")}{tasks}; field state {st}";
            if (!pump) return desc;
            if (!fin)
                try { mlp.Update(); }
                catch (Exception e) { return $"error: the map load: {e.Message} ({desc})"; }
            if ((fin && st != SubSceneManagerMainGame.State.ChangeMap) || now - mapLoadAsked > secs)
                return $"pumped {tick + 1} frames: {desc}";
            return null;
        }

        // why the field isn't ready for a harness warp (null: it is). A map's own script (sc_map_*) can stay alive the
        // whole time the player walks it (map 112's sc_map_20160: every state for 40 s, a mod's atb-configcheck,
        // 2026-11-21), so a script counts only when it isn't one; the main game's sub-scene state says the rest.
        internal static string FieldBusy()
        {
            // Only a map change in flight waits (a map-change race). Waiting out a running event or message did harm: a mod's
            // warps sent in its opening then fired at the 20 s cap, mid-scene, and map 112's own script never let go
            // (a QA run, 2026-11-21), where a warp sent at once had always come up clean. So those warp at once.
            if (InBattle && !StaleBattle()) return "a battle";
            if (FieldMaps.Current == null) return "no field map";
            var st = FieldState();
            if (st == SubSceneManagerMainGame.State.ChangeMap || st == SubSceneManagerMainGame.State.FieldReady ||
                st == SubSceneManagerMainGame.State.Init)
                return $"the field's state is {st}";
            return null;
        }

        // a map's own script can run as long as the map with the player in control (map 112's sc_map_20160, map 119's
        // sc_map_20170): such a one holds nothing up
        internal static bool MapLongScript() =>
            (MapScripts.Current ?? "").StartsWith("sc_map_", StringComparison.Ordinal) && Scene() == "field" &&
            FieldState() == SubSceneManagerMainGame.State.Player;

        // the main game's sub-scene (Player = the player has the field; ChangeMap, FieldReady, Event, Message ...), null
        // when there's none or it can't be read
        internal static SubSceneManagerMainGame.State? FieldState()
        {
            try
            {
                // (kept: a search of every object takes 30 ms and more on a test machine, and the steps that ask each frame
                // ran the game at 5 frames a second)
                var mg = mainGame != null && mainGame.gameObject.activeInHierarchy ? mainGame : mainGame = Object.FindObjectOfType<MainGame>();
                return mg == null ? (SubSceneManagerMainGame.State?)null : mg.CurrentState<SubSceneManagerMainGame.State>();
            }
            // the title still has the main game while a save loads: no field state yet, and nothing to warn about (a won fight
            // failed a merge train on this warning, 2026-12-28)
            catch (Exception e) when (e.Message.Contains("SubSceneManagerTitle")) { return null; }
            catch (Exception e) { Hooks.WarnOnce("harness-field-state", e); return null; }
        }

        static MainGame mainGame;

        // resolution: a launch's -screen-width/-height doesn't hold (the game sets its window from its own config as it
        // starts, 2026-12-10), so the size asked is set again whenever the game's differs (every half second at most)
        static int wantWidth, wantHeight;
        static float resolutionCheckedAt;

        static string Resolution(string[] a)
        {
            if (!TestRun.Headless) return "error: resolution is for headless test runs only";
            if (a.Length < 2 || !int.TryParse(a[0], out int w) || !int.TryParse(a[1], out int h) || w < 160 || h < 120)
                return "error: resolution <width> <height> (e.g. 1280 800)";
            wantWidth = w;
            wantHeight = h;
            Screen.SetResolution(w, h, FullScreenMode.Windowed);
            resolutionCheckedAt = Time.realtimeSinceStartup;
            return $"resolution {w}x{h} asked (was {Screen.width}x{Screen.height}); kept for the run";
        }

        static void KeepResolution()
        {
            if (wantWidth <= 0 || Time.realtimeSinceStartup - resolutionCheckedAt < 0.5f) return;
            resolutionCheckedAt = Time.realtimeSinceStartup;
            try
            {
                if (Screen.width != wantWidth || Screen.height != wantHeight)
                    Screen.SetResolution(wantWidth, wantHeight, FullScreenMode.Windowed);
            }
            catch (Exception e) { Hooks.WarnOnce("harness-resolution", e); }
        }

        static string RunScript(string[] a)
        {
            if (a.Length < 1) return "error: script <name>";
            var why = MapScripts.Start(a[0], cancelReserved: true);
            return why == null ? $"script {a[0]} started" : $"error: {why}";
        }

        // a battle with a monster party as the battle command starts it (the event VM's battles)
        public static string StartBattle(int party) => Battle(new[] { party.ToString() });

        // test runs: the battle's monsters at 1 HP, auto battle in Active mode, so a scene's battle ends in a win
        public static void TestBattleTurn()
        {
            if (!InBattle) return;
            try
            {
                foreach (var e in BattlePlugManager.Instance().GetEnemyUnits() ?? new BattleEnemyData[0])
                {
                    var p = e?.BattleUnitDataInfo?.Parameter;
                    if (p != null && p.CurrentHP > 1) p.CurrentHP = 1;
                }
                var cfg = UserDataManager.Instance()?.Config;
                if (cfg != null) cfg.BattleModeIndex = 0;
                Last.UI.BattleUIManager.Instance?.SetIsAuto(true);
            }
            catch (Exception e) { Hooks.WarnOnce("harness-testbattle", e); }
        }

        static string AutoBattle()
        {
            if (!InBattle) return "error: not in battle";
            var cfg = UserDataManager.Instance()?.Config;
            if (cfg != null) cfg.BattleModeIndex = 0;
            Last.UI.BattleUIManager.Instance?.SetIsAuto(true);
            return "auto battle on (Active mode)";
        }

        static string AutoBattleOff()
        {
            if (!InBattle) return "error: not in battle";
            Last.UI.BattleUIManager.Instance?.SetIsAuto(false);
            return "auto battle off";
        }

        static string Battle(string[] a)
        {
            int pid = a.Length > 0 && int.TryParse(a[0], out var bv) ? bv : -1;
            if (Master.Get<Last.Data.Master.MonsterParty>(pid) == null) return $"error: no party {pid}";
            if (Object.FindObjectOfType<FieldMap>()?.fieldController == null) return "error: not on the field";
            var integ = Last.Interpreter.Integrator.Instance;
            // a map's own script (sc_map_*) can live as long as the map (map 112's sc_map_20160): not an event in the way
            if (MapScripts.MainCoreAlive(integ) && !(integ.scriptName ?? "").StartsWith("sc_map_", StringComparison.Ordinal))
                return $"error: a script runs ({integ.scriptName})";
            string opening = "";
            if (a.Length > 1)
            {
#if FF6_BUILD
                var why = ForceOpening(a[1]);
                if (why.StartsWith("error", StringComparison.Ordinal)) return why;
                opening = ", " + why;
#else
                return "error: a forced opening is FF VI only";
#endif
            }
            var mc = new Last.Interpreter.MainCore();
            var op = new Last.Interpreter.Instructions.Format.Operands();
            op.iValues = new Il2CppInterop.Runtime.InteropTypes.Arrays.Il2CppStructArray<int>(8);
            op.rValues = new Il2CppInterop.Runtime.InteropTypes.Arrays.Il2CppStructArray<double>(8);
            op.sValues = new Il2CppInterop.Runtime.InteropTypes.Arrays.Il2CppStringArray(8);
            for (int k = 0; k < 8; k++) op.sValues[k] = "";
            op.iValues[0] = pid;
            var mn = new Last.Interpreter.Instructions.Format.Mnemonic { mnemonic = "EncountBoss", operands = op };
            mc.currentInstruction = mn;
            Last.Interpreter.Instructions.External.Misc.EncountBoss(mc);
            return $"battle {pid} started{opening}";
        }

#if FF6_BUILD
        // battle <party> <opening>: the encounter type of the next battle, forced instead of rolled, so a test's start is
        // the same every run (a rolled preemptive strike or back attack changes the opening a case waits through, and
        // which side acts first). Taken once, by the next battle's roll, at the highest priority; a formation's own
        // forced side attack (battle flag 27) still applies afterwards.
        static int forcedOpening = int.MinValue;
        static bool openingHooked;
        static string openingAsked;

        static string ForceOpening(string name)
        {
            var names = Enum.GetNames(typeof(BattlePopPlug.PreeMptiveState)).Where(n => n != "Non").ToArray();
            string want = name.ToLowerInvariant() switch
            {
                "back" => "BackAttack",
                "side" => "SideAttack",
                "preemptive" or "first" => "PreeMptive",
                "enemyfirst" or "ambush" => "EnemyPreeMptive",
                _ => name,
            };
            var hit = names.FirstOrDefault(n => n.Equals(want, StringComparison.OrdinalIgnoreCase));
            if (hit == null)
                return $"error: no opening {name} (normal, preemptive, back, side, ambush, or one of {string.Join(" ", names)})";
            if (!openingHooked)
                openingHooked = Ff6.BattleOpening.RegisterType(harmony, "harness opening", _ => TakeOpening(), int.MaxValue);
            if (!openingHooked) return "error: the battle opening hook isn't installed";
            forcedOpening = (int)Enum.Parse(typeof(BattlePopPlug.PreeMptiveState), hit);
            openingAsked = hit;
            return $"opening {hit}";
        }

        static BattlePopPlug.PreeMptiveState? TakeOpening()
        {
            if (forcedOpening == int.MinValue) return null;
            var s = (BattlePopPlug.PreeMptiveState)forcedOpening;
            forcedOpening = int.MinValue;
            return s;
        }
#endif

        // battle, polled: started as above, then the reply waits for the battle's own script. A battle whose script never
        // ran is judged won at once by the game (BattleEndJugment: a win whenever no battle script runs), with nothing
        // defeated. Seen 2026-11-20/21 (boss 446 at speed 3; a mod's battle 25 after a single warp; a mod's battle 72
        // stuck in its opening): `state` right after showed no "script sc_b_..." where good runs showed sc_b_none. Players'
        // battles start from the field's own encounters and events; this is the harness's way in, so it says so loudly
        // (an error a runner can retry from a settled field) instead of a fake win.
        // Since 2026-12-10 the error is for that outcome, not for the missing script alone: a battle can run without
        // one (a mod's party 7404 under another plugin's harness: no sc_b_ script, still in Play with every monster up
        // after 20 s, the party taking hits). With no battle script after 5 s, the reply says the battle runs, unless
        // the game has judged it over (end judgment Win or Lose, or the battle gone).
        // A battle started while a map is still changing hangs the game: one frame a minute from then on (a warp and a
        // battle 1 s later, 2026-12-26). So, like warp, it first waits until the field has settled, 20 s at most.
        static int btPid;
        static float btAsked, btStart, btInBattle;

        static string BattleTick(string[] a, int tick)
        {
            float now = Time.realtimeSinceStartup;
            if (tick == 0) { btAsked = now; btStart = -1f; }
            if (btStart < 0f)
            {
                if (now - btAsked < 20f && FieldState() is SubSceneManagerMainGame.State.ChangeMap or SubSceneManagerMainGame.State.FieldReady) return null;
                var r = Battle(a);
                if (r.StartsWith("error")) return r;
                btPid = int.Parse(a[0]);
                btStart = now;
                btInBattle = -1f;
                return null;
            }
            var bm = BattlePlugManager.Instance();
            if (bm == null || !bm.IsBattle())
            {
                if (btInBattle >= 0f)
                    return $"error: battle {btPid} ended at once with no battle script (the game judged it over, nothing defeated); " +
                           "start it again from a settled field";
                return now - btStart > 30f ? $"error: battle {btPid} didn't start in 30 s" : null;
            }
            if (btInBattle < 0f) btInBattle = now;
            var integ = Last.Interpreter.Integrator.Instance;
            string script = MapScripts.MainCoreAlive(integ) ? integ.scriptName ?? "" : "";
            if (script.StartsWith("sc_b_", StringComparison.Ordinal))
                return $"battle {btPid} started (script {script})";
            if (now - btInBattle <= 5f) return null;
            string end = "?", phase = "?";
            try { end = bm.BattleEndJugment?.GetEndJugment().ToString() ?? "?"; } catch (Exception) { }
            try { phase = Object.FindObjectOfType<BattleController>()?.stateMachine?.Current.ToString() ?? "?"; } catch (Exception) { }
            if (end == "Win" || end == "Lose" || phase.StartsWith("Win", StringComparison.Ordinal) || phase.StartsWith("Lose", StringComparison.Ordinal))
                return $"error: battle {btPid} started without its battle script (none like sc_b_ ran in 5 s; running: " +
                       $"{(script.Length > 0 ? script : "none")}) and the game judged it over ({end}, phase {phase}); start it again from a settled field";
            return $"battle {btPid} started (no battle script ran in 5 s, running: {(script.Length > 0 ? script : "none")}; " +
                   $"the battle runs: phase {phase}, end judgment {end})";
        }

        // test runs: each script's system calls, once per script and call, so an ErrorFactorBase out of Misc.SystemCall
        // ("Invalid System Call": a fight started bare that its story setup should have prepared, two mods' Vargas
        // via `battle 436`, 2026-11-21) is named by the last line before it. A prefix only: the game's call runs as ever.
        static readonly HashSet<string> sysCallsSeen = new HashSet<string>();

        // A windowless game never hands the world map mesh its map texture (BirdViewMesh.mapRenderTexture stays null),
        // and BirdViewController.ChangeAllTextureFilterMode throws on that. The game calls it from
        // FrontRenderTarget.SetMainRenderTex (through PostProcessLite.SetFakeCRT) whenever the screen changes target, so
        // in a windowless run the throw cut short the switch to a battle: the battle played with the field cameras on
        // and the battle camera off, and every picture of it was black (FF V, 2026-12-10). Boarding a chocobo throws
        // the same way. Test runs only: the world map's pre-render camera target stands in, as a window's run gets one.
        static bool worldMapTextureNoted;

        static void HookWorldMapTexture(Harmony h)
        {
            try
            {
                var m = AccessTools.Method(typeof(Last.Map.BirdViewController), "ChangeAllTextureFilterMode");
                if (m != null) Hooks.Patch(h, m, typeof(Harness), prefix: nameof(WorldMapTexture_Prefix));
            }
            catch (Exception e) { Kit.Warn($"[harness] world map texture guard not hooked: {e.Message}"); }
        }

        public static void WorldMapTexture_Prefix(Last.Map.BirdViewController __instance)
        {
            try
            {
                var mesh = __instance?.birdView?.birdViewMeshCmp;
                if (mesh == null || mesh.mapRenderTexture != null) return;
                foreach (var cam in Resources.FindObjectsOfTypeAll<Camera>())
                    if (cam != null && cam.name == "CameraBirdViewRT" && cam.targetTexture != null)
                    {
                        mesh.mapRenderTexture = cam.targetTexture;
                        if (!worldMapTextureNoted)
                        {
                            worldMapTextureNoted = true;
                            Kit.Info($"[harness] world map mesh had no map texture (a windowless run): {cam.targetTexture.name} stands in");
                        }
                        return;
                    }
            }
            catch (Exception e) { Hooks.WarnOnce("harness-world-map-texture", e); }
        }

        static void HookSystemCalls(Harmony h)
        {
            var m = AccessTools.Method(typeof(Last.Interpreter.Instructions.External.Misc), "SystemCall");
            if (m != null) Hooks.Patch(h, m, typeof(Harness), prefix: nameof(SystemCall_Prefix));
        }

        public static void SystemCall_Prefix(Last.Interpreter.MainCore __0)
        {
            try
            {
                var sv = __0?.currentInstruction?.operands?.sValues;
                string call = sv != null && sv.Length > 0 ? sv[0] : "?";
                var integ = Last.Interpreter.Integrator.Instance;
                string script = MapScripts.MainCoreAlive(integ) ? integ.scriptName : "?";
                if (sysCallsSeen.Count < 2000 && sysCallsSeen.Add(script + "|" + call))
                    Kit.Info($"[harness] system call {call} in {script}");
            }
            catch (Exception) { }
        }

        static string Encount(string[] a)
        {
            int pid = a.Length > 0 && int.TryParse(a[0], out var pv) ? pv : -1;
            var fc = Object.FindObjectOfType<FieldMap>()?.fieldController;
            var party = Master.Get<Last.Data.Master.MonsterParty>(pid);
            if (fc == null) return "error: not on the field";
            if (party == null) return $"error: no party {pid}";
            fc.Last_Map_IMapEncounter_ExcuteEncount(party, party.BattleBackgroundAssetId);
            return $"encounter {pid} started";
        }

        // --- what the game shows ---------------------------------------------------------------------

        public static bool InBattle
        {
            get
            {
                var b = BattlePlugManager.Instance();
                return b != null && b.IsBattle();
            }
        }

        public static string Scene()
        {
            if (InBattle && !StaleBattle()) return "battle";
            if (Object.FindObjectOfType<FieldMap>()?.fieldController != null) return "field";
            if (Object.FindObjectOfType<Last.UI.KeyInput.TitleWindowController>() != null) return "title";
            return "other";
        }

        // --- test runs only: the opening logos ------------------------------------------------------------
        // ~13 s of a ~32 s start to the title (PORTING.md "startup time"): SceneSplash goes to the title when its
        // Update sees loadFinished, messageIsReady and animFinished; OnSplashAnimationFinished sets the last one and
        // asks for the title. Here it's called as soon as the game has loaded, and the logos' own later call dropped.
        // The user had the PLAYER-facing skip removed (2026-11-12: "remove the skip logo stuff"): this one runs only
        // in a headless test run (Application.isBatchMode: tools/probe_headless.ps1, kit.py run), never in a player's
        // game, and only from a test run's start (Harness.Start, a mod probe's). One kit copy does it per process.
        static int splashStep;   // 0 waiting for the load, 1 asked for the title, 2 done

        public static void SkipLogosInTestRun(Harmony h)
        {
            if (!TestRun.Headless) return;
            if (AppDomain.CurrentDomain.GetData("prkit.testrun.logoskip") != null) return;
            AppDomain.CurrentDomain.SetData("prkit.testrun.logoskip", "on");
            var upd = AccessTools.Method(typeof(SceneSplash), "Update");
            var fin = AccessTools.Method(typeof(SceneSplash), "OnSplashAnimationFinished");
            if (upd == null || fin == null) { Kit.Info("[harness] no SceneSplash.Update: the logos play"); return; }
            try
            {
                h.Patch(upd, prefix: new HarmonyMethod(typeof(Harness), nameof(SplashUpdate_Prefix)));
                h.Patch(fin, prefix: new HarmonyMethod(typeof(Harness), nameof(SplashFinished_Prefix)));
                Kit.Info("[harness] test run: the opening logos will be skipped");
            }
            catch (Exception e) { Kit.Warn($"[harness] logo skip not hooked: {e.Message}"); }
        }

        public static void SplashUpdate_Prefix(SceneSplash __instance)
        {
            if (splashStep != 0 || __instance == null) return;
            try
            {
                if (!__instance.loadFinished || !__instance.messageIsReady || __instance.animFinished) return;
                splashStep = 1;
                __instance.OnSplashAnimationFinished();
                splashStep = 2;
                Kit.Info($"[harness] test run: the opening logos skipped ({Time.realtimeSinceStartup:0.0} s after the start)");
            }
            catch (Exception e) { splashStep = 2; Kit.Warn($"[harness] logo skip: {e.Message}"); }
        }

        // the logos' own call after ours (a second title request) is dropped; ours (step 1) goes through
        public static bool SplashFinished_Prefix() => splashStep != 2;

        // --- turbo: the frame clock (the headless form of frame skip) ------------------------------------
        // The user, 2026-11-21: "can we frame-skip too". A headless run draws nothing, so there's no drawing to skip;
        // what holds it back is the clock: the game advances by real time. Time.captureDeltaTime makes every frame
        // advance exactly k/60 s of game time (Time.time and Time.unscaledTime alike; only realtimeSinceStartup,
        // which the harness's own timeouts use, stays real), and with no frame cap the game runs as many frames as the
        // CPU allows. k 1 is the plain frame clock (a scene running 150 frames a second plays 2.5x; the same frames in
        // the same order, so a run is also more repeatable); k > 1 makes each frame stand for k (a real frame skip:
        // a step k times as long). Below 60 frames a second, k 1 runs the game slower than real time: "clock" tells.
        // Never for timing checks (a mod's atb/turn_cycle/status_timers, a mod's formula probe, real-time comparisons).
        static int turboK;   // 0: off
        static readonly HashSet<string> uncapOwners = new HashSet<string>();
        static int[] capSaved;   // targetFrameRate, vSyncCount before the first owner

        // the frame cap off while any owner ("fast", "turbo") wants it so; back as it was when the last one lets go
        static void Uncap(string owner, bool on)
        {
            if (on)
            {
                if (uncapOwners.Count == 0) capSaved = new[] { Application.targetFrameRate, QualitySettings.vSyncCount };
                uncapOwners.Add(owner);
                Application.targetFrameRate = -1;
                QualitySettings.vSyncCount = 0;
            }
            else if (uncapOwners.Remove(owner) && uncapOwners.Count == 0 && capSaved != null)
            {
                Application.targetFrameRate = capSaved[0];
                QualitySettings.vSyncCount = capSaved[1];
                capSaved = null;
            }
        }

        // "turbo" at one sixtieth a frame for a while (a battle that stands: see HarnessFights), then back at its own pace
        internal static bool EaseTurbo(bool ease)
        {
            if (turboK < 2) return false;
            Time.captureDeltaTime = (ease ? 1 : turboK) / 60f;
            return true;
        }

        static string Turbo(string[] a)
        {
            if (a.Length == 0) return (turboK > 0 ? $"turbo on (k {turboK}: {turboK}/60 s a frame)" : "turbo off") + "; " + ClockText();
            string w = a[0].ToLowerInvariant();
            if (w == "off" || w == "0")
            {
                if (turboK == 0) return "turbo off already";
                Time.captureDeltaTime = 0f;
                turboK = 0;
                Uncap("turbo", false);
                ResetClock();
                return "turbo off: the game's clock is real time again";
            }
            string ks = w == "on" ? (a.Length > 1 ? a[1] : "1") : w;
            if (!int.TryParse(ks, out int k) || k < 1 || k > 10) return "error: turbo [on [k] | k | off], k 1-10";
            turboK = k;
            Time.captureDeltaTime = k / 60f;
            Uncap("turbo", true);
            ResetClock();
            return $"turbo on: {k}/60 s of game time a frame, no frame cap (time scale {Time.timeScale:0.##}; clock: measured from now)";
        }

        // the clock over the last 2 s of real time: frames, game time (unscaled and scaled) per real second
        static float clockAt = -1f, clockUnscaled, clockScaled;
        static int clockFrame;
        static string clockText = "not measured yet (2 s)";

        static void ResetClock()
        {
            clockAt = -1f;
            clockText = "not measured yet (2 s)";
        }

        // the longest single frame (real time) since the last "clock": a hitch, such as a menu's first open
        static float frameAt = -1f, longestFrame;
        static int longestFrameNo;

        static string LongestFrame()
        {
            var text = longestFrame > 0f ? $"longest frame {longestFrame * 1000f:0} ms (frame {longestFrameNo}, {Time.frameCount - longestFrameNo} ago)" : "longest frame n/a";
            longestFrame = 0f;
            return text;
        }

        static void MeasureClock()
        {
            float now = Time.realtimeSinceStartup;
            if (frameAt >= 0f && now - frameAt > longestFrame) { longestFrame = now - frameAt; longestFrameNo = Time.frameCount; }
            frameAt = now;
            if (clockAt < 0f)
            {
                clockAt = now;
                clockUnscaled = Time.unscaledTime;
                clockScaled = Time.time;
                clockFrame = Time.frameCount;
                return;
            }
            float dt = now - clockAt;
            if (dt < 2f) return;
            clockText = $"{(Time.frameCount - clockFrame) / dt:0} frames/s, game time {(Time.unscaledTime - clockUnscaled) / dt:0.00}x " +
                        $"(scaled {(Time.time - clockScaled) / dt:0.00}x) over {dt:0.0} s";
            clockAt = now;
            clockUnscaled = Time.unscaledTime;
            clockScaled = Time.time;
            clockFrame = Time.frameCount;
        }

        static string ClockText() =>
            $"clock: {clockText}; {LongestFrame()}; turbo {(turboK > 0 ? turboK.ToString() : "off")}, time scale {Time.timeScale:0.##}, " +
            $"frame cap {Application.targetFrameRate}, vSync {QualitySettings.vSyncCount}";

        // --- fast on|off: a test run's quick game ---------------------------------------------------------
        // Active battle mode (Wait stops time in open menus), the battle speed whose factor is largest
        // (BattleUtility.GetBattleSpeedByConfigValue), the battle-message speed whose time is shortest
        // (Message.battleMessageSpeedTable), and no frame cap (targetFrameRate -1, vSync 0). The config is never saved
        // in a test run (TestRun.BlockSaves); "off" puts the values from before "on" back.
        static int[] fastSaved;

        static string Fast(string[] a)
        {
            bool on = a.Length == 0 || !a[0].Equals("off", StringComparison.OrdinalIgnoreCase);
            var cfg = UserDataManager.Instance()?.Config;
            if (!on)
            {
                if (fastSaved == null) return "fast off already";
                if (cfg != null)
                {
                    cfg.BattleModeIndex = fastSaved[0];
                    cfg.BattleSpeed = fastSaved[1];
                    cfg.BattleMessageSpeed = fastSaved[2];
                }
                Uncap("fast", false);   // (the cap comes back once turbo is off too)
                fastSaved = null;
                return "fast off: battle mode, battle speed, battle messages and frame rate as before";
            }
            if (cfg == null) return "error: no config yet (at the title or later)";
            if (fastSaved == null)
                fastSaved = new[] { cfg.BattleModeIndex, cfg.BattleSpeed, cfg.BattleMessageSpeed, Application.targetFrameRate, QualitySettings.vSyncCount };
            var notes = new List<string>();
            cfg.BattleModeIndex = 0;
            int bestSpeed = cfg.BattleSpeed;
            float bestFactor = float.MinValue;
            var factors = new List<string>();
            for (int i = 0; i < 10; i++)
            {
                float f;
                try { f = BattleUtility.GetBattleSpeedByConfigValue(i); }
                catch (Exception) { break; }
                factors.Add($"{i}:{f:0.###}");
                if (f > bestFactor) { bestFactor = f; bestSpeed = i; }
            }
            cfg.BattleSpeed = bestSpeed;
            notes.Add($"battle speed {fastSaved[1]} -> {bestSpeed} (factors {string.Join(" ", factors)})");
            try
            {
                var table = Last.Interpreter.Instructions.Message.battleMessageSpeedTable;
                int bestMsg = cfg.BattleMessageSpeed;
                float bestTime = float.MaxValue;
                var times = new List<string>();
                for (int i = 0; i < 10; i++)
                {
                    if (table == null || !table.ContainsKey(i)) continue;
                    float t = table[i];
                    times.Add($"{i}:{t:0.###}");
                    if (t < bestTime) { bestTime = t; bestMsg = i; }
                }
                if (times.Count > 0) cfg.BattleMessageSpeed = bestMsg;
                notes.Add($"battle messages {fastSaved[2]} -> {cfg.BattleMessageSpeed} (times {(times.Count > 0 ? string.Join(" ", times) : "not loaded yet")})");
            }
            catch (Exception e) { notes.Add($"battle messages: {e.GetType().Name}"); }
            Uncap("fast", true);
            notes.Add($"frame rate cap {fastSaved[3]} -> none, vSync {fastSaved[4]} -> 0");
            return "fast on: Active battles; " + string.Join("; ", notes);
        }

        // the battle flag left up with no battle: no units and no battle phase (live, 2026-11-20: the title's attract
        // demo went back to the title mid-battle, and "scene battle" stayed through the next New Game's field)
        internal static bool StaleBattle()
        {
            try
            {
                var b = BattlePlugManager.Instance();
                if ((b?.GetPlayerUnits()?.Length ?? 0) > 0 || (b?.GetEnemyUnits()?.Length ?? 0) > 0) return false;
                var phase = Object.FindObjectOfType<BattleController>()?.stateMachine?.Current.ToString();
                return phase == null || phase == "None";
            }
            catch (Exception) { return false; }
        }

        // --- shot: the game's picture as a PNG -----------------------------------------------------
        // A windowless run (-batchmode with a graphics device: probe_headless.ps1 -Graphics) has no
        // screen, and Unity draws no camera on its own there, so the frame is drawn here the way the
        // game draws it (FrontRenderTarget; the HD-2D plugin's notes):
        //   1. the off-screen cameras in depth order into their layers: the field (CameraTileMap, then
        //      CameraFieldMain) into 'Field', the world map into 'BirdView', battles into 'Battle', the
        //      UI into 'Overlay'. Each layer is cleared first (a camera that only clears depth, like the
        //      fades, would otherwise pile up), and a UI camera the game renders by hand (disabled, but
        //      an active canvas draws through it: CameraUI) is drawn too;
        //   2. the screen cameras into one texture: CameraFrontFilter draws the game's composite
        //      (_MainGameTex + _OverlayTex) and the frame around it;
        //   3. canvases drawn straight to the screen, on top, through a camera of our own that sees
        //      only their layers (far from the map, so no world object gets in);
        //   4. a plugin's own screen (IMGUI, on no camera or canvas) if one is open (GuiPage). Unity makes no IMGUI pass in a
        //      windowless run, so Paint makes one here, the way UI Toolkit does for an IMGUIContainer;
        //   5. scaled to the size asked for (a width alone keeps the screen's shape), then the PNG.
        // 'layers' also writes each layer as <name>_layer<i>_<layer>.png (with its alpha).
        // The user, 2026-11-20: "use the PC to take screenshots" (of a mod's dialogue; never the desktop),
        // then "finish the screenshot command; we'll need that for later".
        sealed class Picture
        {
            public RenderTexture Rt;
            public List<RenderTexture> Layers;
            public int LayerCams, ScreenCams, Canvases;
            public bool Page;           // a plugin's screen drew over it
        }
        static readonly List<(Func<bool> Open, Action Draw)> guiPages = new List<(Func<bool>, Action)>();
        static ObjectGUIState guiState;
        static readonly HashSet<int> drawnLayers = new HashSet<int>();     // the off-screen layers the last picture drew
        static Event guiEvent;              // kept: the engine holds its pointer

        // a screen a plugin draws in its OnGUI: "shot" shows it too while it is open
        public static void GuiPage(Func<bool> open, Action draw) => guiPages.Add((open, draw));

        static void Paint(Action draw, RenderTexture rt)
        {
            var target = RenderTexture.active;
            var ev = Event.current;
            RenderTexture.active = rt;
            GL.PushMatrix();
            GL.LoadPixelMatrix(0, rt.width, rt.height, 0);
            GUIUtility.BeginContainer(guiState ??= new ObjectGUIState());
            try
            {
                Event.current = guiEvent = new Event { type = EventType.Repaint, mousePosition = new Vector2(-1000, -1000) };
                GUIUtility.ResetGlobalState();
                GUIClip.Internal_PushParentClip(Matrix4x4.identity, new Rect(0, 0, rt.width, rt.height));
                try { draw(); }
                finally { GUIClip.Internal_PopParentClip(); }
            }
            finally
            {
                GUIUtility.EndContainer();
                if (ev != null) Event.current = ev;
                else Event.s_Current = null;    // the setter takes no null
                GL.PopMatrix();
                RenderTexture.active = target;
            }
        }

        static string Shot(string[] a, int tick)
        {
            if (a.Length < 1) return "error: shot <file.png> [width [height]] [layers] [world]";
            Picture p = null;
            try
            {
                p = Compose(canvases: !a.Skip(1).Any(x => x.Equals("world", StringComparison.OrdinalIgnoreCase)));
                foreach (var (open, draw) in guiPages)
                {
                    if (!open()) continue;
                    Paint(draw, p.Rt);
                    p.Page = true;
                }
                return WriteShot(a, p);
            }
            catch (Exception e) { return $"error: {e.GetType().Name}: {e.Message}"; }
            finally { if (p != null) Free(ref p.Rt); }
        }

        // canvases false: only what the cameras that are on see. A scene the game shows with its UI camera off (a title's
        // demo) is otherwise covered by the windows left open under it.
        static Picture Compose(bool canvases = true)
        {
            int sw = Math.Max(16, Screen.width), sh = Math.Max(16, Screen.height);
            var rt = new RenderTexture(sw, sh, 24);
            bool done = false;
            var restore = new List<(Canvas canvas, RenderMode mode, Camera cam, float plane)>();
            GameObject temp = null;
            try
            {
                // cameras the active canvases draw through (a disabled one among them is rendered by hand)
                var canvasCams = new HashSet<IntPtr>();
                foreach (var cv in Object.FindObjectsOfType<Canvas>())
                    if (canvases && cv != null && cv.isRootCanvas && cv.enabled && cv.gameObject.activeInHierarchy && cv.worldCamera != null)
                        canvasCams.Add(cv.worldCamera.Pointer);
                var cams = new List<Camera>();
                foreach (var c in Resources.FindObjectsOfTypeAll<Camera>())
                {
                    if (c == null || !c.gameObject.scene.IsValid() || !c.gameObject.activeInHierarchy) continue;
                    if (c.enabled || (c.targetTexture != null && canvasCams.Contains(c.Pointer))) cams.Add(c);
                }
                cams.Sort((x, y) => x.depth.CompareTo(y.depth));
                // 1. the layers
                var layerRts = new List<RenderTexture>();
                int offCams = 0;
                // A room's overlay (a cave's embers, a castle's fog) is a layer the field's camera draws from, and its own
                // camera comes after the field's. A windowless game draws its cameras only here, so a layer no picture has
                // drawn yet holds whatever the video memory had: the layers are drawn once more, and the field sees it drawn.
                bool settled = cams.All(c => c.targetTexture == null || drawnLayers.Contains(c.targetTexture.GetInstanceID()));
                for (int pass = settled ? 1 : 0; pass < 2; pass++)
                {
                    layerRts.Clear();
                    offCams = 0;
                    foreach (var c in cams)
                    {
                        var t = c.targetTexture;
                        if (t == null) continue;
                        if (!layerRts.Any(l => l.Pointer == t.Pointer))
                        {
                            layerRts.Add(t);
                            Clear(t);
                        }
                        c.Render();
                        offCams++;
                    }
                }
                drawnLayers.Clear();
                foreach (var t in layerRts) drawnLayers.Add(t.GetInstanceID());
                // 2. the screen cameras
                bool first = true;
                int screenCams = 0;
                foreach (var c in cams)
                {
                    if (c.targetTexture != null || !c.enabled) continue;
                    var oldFlags = c.clearFlags;
                    if (!first && c.clearFlags == CameraClearFlags.Skybox) c.clearFlags = CameraClearFlags.Depth;
                    c.targetTexture = rt;
                    try { c.Render(); }
                    finally { c.targetTexture = null; c.clearFlags = oldFlags; }
                    first = false;
                    screenCams++;
                }
                // 3. canvases drawn straight to the screen
                var overlayCanvases = new List<Canvas>();
                foreach (var cv in Object.FindObjectsOfType<Canvas>())
                    if (canvases && cv != null && cv.isRootCanvas && cv.enabled && cv.gameObject.activeInHierarchy && cv.renderMode == RenderMode.ScreenSpaceOverlay)
                        overlayCanvases.Add(cv);
                if (overlayCanvases.Count > 0)
                {
                    temp = new GameObject("prkit-shot-ui");
                    temp.transform.position = new Vector3(50000f, 50000f, -50000f);
                    var ui = temp.AddComponent<Camera>();
                    ui.enabled = false;
                    ui.clearFlags = CameraClearFlags.Depth;
                    ui.orthographic = true;
                    ui.nearClipPlane = 0.01f;
                    ui.farClipPlane = 1000f;
                    int mask = 0;
                    foreach (var cv in overlayCanvases)
                        foreach (var tr in cv.GetComponentsInChildren<Transform>(true)) mask |= 1 << tr.gameObject.layer;
                    ui.cullingMask = mask;
                    overlayCanvases.Sort((x, y) => x.sortingOrder.CompareTo(y.sortingOrder));
                    foreach (var cv in overlayCanvases)
                    {
                        restore.Add((cv, cv.renderMode, cv.worldCamera, cv.planeDistance));
                        cv.renderMode = RenderMode.ScreenSpaceCamera;
                        cv.worldCamera = ui;
                        cv.planeDistance = 100f;
                    }
                    Canvas.ForceUpdateCanvases();
                    ui.targetTexture = rt;
                    ui.Render();
                    ui.targetTexture = null;
                }
                done = true;
                return new Picture { Rt = rt, Layers = layerRts, LayerCams = offCams, ScreenCams = screenCams, Canvases = overlayCanvases.Count };
            }
            finally
            {
                foreach (var (cv, mode, cam, plane) in restore)
                    if (cv != null) { cv.renderMode = mode; cv.worldCamera = cam; cv.planeDistance = plane; }
                if (temp != null) Object.Destroy(temp);
                if (!done) Free(ref rt);
            }
        }

        // the PNG (and the layers)
        static string WriteShot(string[] a, Picture p)
        {
            string path = a[0];
            int sw = p.Rt.width, sh = p.Rt.height;
            var nums = a.Skip(1).Where(x => int.TryParse(x, out _)).Select(int.Parse).ToList();
            int ow = nums.Count > 0 ? Math.Max(16, nums[0]) : sw;
            int oh = nums.Count > 1 ? Math.Max(16, nums[1]) : (int)Math.Round((double)ow * sh / sw);
            var outRt = p.Rt;
            if (ow != sw || oh != sh)
            {
                outRt = new RenderTexture(ow, oh, 0);
                Graphics.Blit(p.Rt, outRt);
            }
            File.WriteAllBytes(path, Png(outRt, out bool blank));
            if (outRt != p.Rt) Free(ref outRt);
            var notes = new List<string>();
            if (a.Skip(1).Any(x => x.Equals("layers", StringComparison.OrdinalIgnoreCase)))
            {
                string stem = Path.Combine(Path.GetDirectoryName(Path.GetFullPath(path)) ?? ".", Path.GetFileNameWithoutExtension(path));
                for (int i = 0; i < p.Layers.Count; i++)
                {
                    string lp = $"{stem}_layer{i}_{p.Layers[i].name}.png";
                    File.WriteAllBytes(lp, Png(p.Layers[i], out _, alpha: true));
                    notes.Add(Path.GetFileName(lp));
                }
            }
            return $"shot {path}: {ow}x{oh} from {sw}x{sh}{(blank ? " (one colour: a fade, or nothing drawn)" : "")}; {p.LayerCams} layer cameras into " +
                   $"{p.Layers.Count} layers, {p.ScreenCams} screen cameras, {p.Canvases} screen canvases{(p.Page ? ", a plugin's screen" : "")}" +
                   (notes.Count > 0 ? "; " + string.Join(", ", notes) : "");
        }

        static void Clear(RenderTexture t)
        {
            var was = RenderTexture.active;
            RenderTexture.active = t;
            GL.Clear(true, true, Color.clear);
            RenderTexture.active = was;
        }

        static void Free(ref RenderTexture t)
        {
            if (t == null) return;
            t.Release();
            Object.Destroy(t);
            t = null;
        }

        // a render texture's pixels as a PNG (alpha kept for a layer); blank: one colour throughout
        static byte[] Png(RenderTexture src, out bool blank, bool alpha = false)
        {
            var was = RenderTexture.active;
            RenderTexture.active = src;
            var tex = new Texture2D(src.width, src.height, alpha ? TextureFormat.RGBA32 : TextureFormat.RGB24, false);
            tex.ReadPixels(new Rect(0, 0, src.width, src.height), 0, 0);
            tex.Apply();
            RenderTexture.active = was;
            blank = true;
            var px = tex.GetPixels32();
            for (int i = 1; i < px.Length && blank; i += 97)
                if (px[i].r != px[0].r || px[i].g != px[0].g || px[i].b != px[0].b || px[i].a != px[0].a) blank = false;
            byte[] png = ImageConversion.EncodeToPNG(tex);
            Object.Destroy(tex);
            return png;
        }

        // the screen fade (FadeOut, FadeIn and Flash of a script end once the renderer's alpha is the picture's, or 0)
        internal static string FadeInfo()
        {
            var f = Il2CppSystem.Fade.FadeManager.Instance;
            if (f == null) return "fade: none";
            var i = f.fadeImage;
            var r = f.canvasRenderer;
            var root = i?.canvas?.rootCanvas;
            string Of(Color c) => $"{c.r:0.##},{c.g:0.##},{c.b:0.##},{c.a:0.######}";
            return $"fade: on {f.isActiveAndEnabled} picture {(i == null ? "none" : $"on {i.isActiveAndEnabled} colour {Of(i.color)}")} " +
                   $"renderer {(r == null ? "none" : $"{Of(r.GetColor())} alpha {r.GetAlpha():0.######}{(i != null && i.canvasRenderer != null && i.canvasRenderer.Pointer != r.Pointer ? " NOT the picture's" : "")}")} " +
                   $"target {Of(f.targetColor)} out {f.IsStateFadeOut()} in {f.IsStateFadeIn()} finished {f.IsFadeFinish()}/{f.ColorFadeIsFinished()} " +
                   $"canvas {(root == null ? "none" : $"{root.name} {root.renderMode} on {root.isActiveAndEnabled}")}, time scale {Time.timeScale}, frame {Time.unscaledDeltaTime:0.####} s";
        }

        static string ShotInfo()
        {
            var sb = new StringBuilder($"screen {Screen.width}x{Screen.height}");
            try
            {
                foreach (var c in Resources.FindObjectsOfTypeAll<Camera>())
                {
                    if (c == null || !c.gameObject.scene.IsValid()) continue;   // prefabs aren't in a scene
                    var t = c.targetTexture;
                    sb.Append($" | cam {c.name} on {c.enabled && c.gameObject.activeInHierarchy} depth {c.depth} target {(t == null ? "screen" : $"{t.name} {t.width}x{t.height}")}" +
                              $" rect {c.pixelRect.width}x{c.pixelRect.height} ortho {c.orthographic}/{c.orthographicSize:0.##} mask {c.cullingMask:x} clear {c.clearFlags}");
                }
                foreach (var ri in Object.FindObjectsOfType<UnityEngine.UI.RawImage>())
                {
                    if (ri == null || ri.texture == null) continue;
                    var root = ri.canvas != null ? ri.canvas.rootCanvas : null;
                    sb.Append($" | image {ri.name} shows {ri.texture.name} {ri.texture.width}x{ri.texture.height} on {ri.enabled && ri.gameObject.activeInHierarchy}" +
                              $" canvas {(root == null ? "-" : root.name + " " + root.renderMode)} material {(ri.material == null || ri.material.shader == null ? "-" : ri.material.shader.name)}");
                }
                foreach (var cv in Object.FindObjectsOfType<Canvas>())
                {
                    if (cv == null || !cv.isRootCanvas) continue;
                    sb.Append($" | canvas {cv.name} {cv.renderMode} cam {(cv.worldCamera == null ? "-" : cv.worldCamera.name)} on {cv.enabled && cv.gameObject.activeInHierarchy} order {cv.sortingOrder}");
                }
            }
            catch (Exception e) { sb.Append($" | error {e.GetType().Name}: {e.Message}"); }
            return sb.ToString();
        }

        static string EnemyHp(string[] a)
        {
            if (!InBattle) return "error: not in battle";
            if (a.Length < 1 || !int.TryParse(a[0], out int hp) || hp < 1) return "error: enemyhp <hp >= 1> [unique]";
            int only = a.Length > 1 && int.TryParse(a[1], out int u) ? u : -1;
            var done = new List<string>();
            foreach (var e in BattlePlugManager.Instance().GetEnemyUnits() ?? new BattleEnemyData[0])
            {
                var p = e?.BattleUnitDataInfo?.Parameter;
                if (p == null || p.CurrentHP <= 0 || (only >= 0 && e.UniqueId != only)) continue;
                p.CurrentHP = Math.Min(hp, p.ConfirmedMaxHp());
                done.Add($"{Who(e)} (unique {e.UniqueId}) {p.CurrentHP}");
            }
            return done.Count == 0 ? "no enemy changed" : "enemy HP: " + string.Join(", ", done);
        }

        // keepalive: a test's party doesn't wipe (a strong monster party against a test save's party: a sweep's Lose
        // flakes); checked every 15 frames, living members only (a KO stays a KO)
        static bool keepAlive, keepFit;

        // the statuses that stop a member acting or aiming, KO among them (with these go all the game counts as fallen,
        // Condition.GameOverTarget: Omega sends the party out of the battle one by one)
        static readonly Last.Defaine.ConditionType[] Disabling =
        {
            Last.Defaine.ConditionType.UnableFight, Last.Defaine.ConditionType.Mineralization, Last.Defaine.ConditionType.SlowlyMineralization,
            Last.Defaine.ConditionType.Confusion, Last.Defaine.ConditionType.Bersak, Last.Defaine.ConditionType.Sleep,
            Last.Defaine.ConditionType.Paralysis, Last.Defaine.ConditionType.Stop, Last.Defaine.ConditionType.Kappa,
            Last.Defaine.ConditionType.Frog, Last.Defaine.ConditionType.Pig, Last.Defaine.ConditionType.Zombie,
            Last.Defaine.ConditionType.Blind, Last.Defaine.ConditionType.Doom, Last.Defaine.ConditionType.Manipulate,
            (Last.Defaine.ConditionType)671,        // DoomZonbie: its count makes the whole party zombies at one moment, and the battle is lost before the next cure
        };

        // a party member stood back up, those statuses cured and the HP full; whether anything changed
        internal static bool MakeFit(BattleConditionController cc, BattlePlayerData u)
        {
            var p = u?.BattleUnitDataInfo?.Parameter;
            if (p == null) return false;
#if FF4_BUILD
            // Several rows share a type (e.g. the four durations of Stop). Cure the actual
            // row on the fighter. Removal mutates CurrentConditionList, so snapshot it first.
            bool changed = false;
            if (p.CurrentConditionList != null)
                foreach (var c in p.CurrentConditionList.ToArray())
                    if (c != null && (c.GameOverTarget != 0 || Disabling.Contains((Last.Defaine.ConditionType)c.ConditionType)))
                    {
                        cc.InterruptRemoveCondition(u, c.Id);
                        changed = true;
                    }
#else
            HashSet<Last.Defaine.ConditionType> has = new HashSet<Last.Defaine.ConditionType>(), fallen = new HashSet<Last.Defaine.ConditionType>();
            if (p.CurrentConditionList != null) foreach (var c in p.CurrentConditionList) if (c != null)
                    { has.Add((Last.Defaine.ConditionType)c.ConditionType); if (c.GameOverTarget != 0) fallen.Add((Last.Defaine.ConditionType)c.ConditionType); }
            bool changed = false;
            foreach (var t in Disabling.Union(fallen)) if (has.Contains(t)) { cc.InterruptRemoveCondition(u, t); changed = true; }
#endif
            if (p.CurrentHP < p.ConfirmedMaxHp()) { p.CurrentHP = p.ConfirmedMaxHp(); changed = true; }
            return changed;
        }

        static string KeepAlive(string[] a)
        {
            if (a.Length > 0)
            {
                keepFit = a[0].Equals("fit", StringComparison.OrdinalIgnoreCase);
                keepAlive = keepFit || a[0].Equals("on", StringComparison.OrdinalIgnoreCase);
            }
            return $"keepalive {(keepFit ? "fit" : keepAlive ? "on" : "off")}";
        }

        static void KeepAliveTick()
        {
            if (!keepAlive || Time.frameCount % 15 != 0 || !InBattle) return;
#if FF4_BUILD || FF5_BUILD || FF6_BUILD
            if (HarnessFights.ToLose) return;
#endif
            try
            {
                // (a fallen fighter raised while the battle still sets its units up leaves it in phase InBattle for good)
                var cc = keepFit && $"{Object.FindObjectOfType<BattleController>()?.stateMachine?.Current}" == "Play" ? BattlePlugManager.Instance().BattleConditionController : null;
                foreach (var u in BattlePlugManager.Instance().GetPlayerUnits() ?? new BattlePlayerData[0])
                {
                    var p = u?.BattleUnitDataInfo?.Parameter;
                    if (cc != null) MakeFit(cc, u);
                    if (p == null || p.CurrentHP <= 0) continue;
                    p.CurrentHP = p.ConfirmedMaxHp();
                    p.CurrentMP = p.ConfirmedMaxMp();
                }
            }
            catch (Exception e) { Hooks.WarnOnce("harness-keepalive", e); }
        }
#if !FF6_BUILD

        internal static string EndFight()
        {
            if (!InBattle) return "error: not in battle";
            var battle = BattlePlugManager.Instance();
            var cc = battle.BattleConditionController;
            if (cc == null) return "error: no condition controller";
            var done = new List<string>();
            foreach (var e in battle.GetEnemyUnits() ?? new BattleEnemyData[0])
            {
                var p = e?.BattleUnitDataInfo?.Parameter;
                if (p == null || p.CurrentHP <= 0) continue;
                p.CurrentHP = 0;
                cc.InterruptAddCondition(e, Last.Defaine.ConditionType.UnableFight);
                done.Add($"{Who(e)} (unique {e.UniqueId})");
            }
            return done.Count == 0 ? "no enemy left" : "knocked out: " + string.Join(", ", done);
        }
#endif

        static string State()
        {
            var sb = new StringBuilder();
            sb.Append($"frame {Time.frameCount}; scene {Scene()}; map {UserDataManager.Instance()?.CurrentMapId}");
            var scenes = new List<string>();
            for (int i = 0; i < UnityEngine.SceneManagement.SceneManager.sceneCount; i++)
                scenes.Add(UnityEngine.SceneManagement.SceneManager.GetSceneAt(i).name);
            sb.Append($"; unity scenes [{string.Join(" ", scenes)}]");
            // the title screen: its idle demo runs on a field of its own, so "scene" can say field there
            var ktw = Object.FindObjectOfType<Last.UI.KeyInput.TitleWindowController>();
            if (ktw != null) sb.Append($"; title window ({TitleState(ktw)})");
            else if (Object.FindObjectOfType<Last.UI.Touch.TitleWindowController>() != null) sb.Append("; title window");
#if FF4_BUILD || FF5_BUILD || FF6_BUILD
            // the field's game over (a script's, not a lost battle's): its "continue" window
            try { if (Last.Management.FieldGameOverPopupClient.Instance()?.IsOpen() == true) sb.Append("; game over window"); }
            catch (Exception) { }
#endif
            // (the title screen's battle manager throws from GetPlayerUnits: state must still answer there,
            // or a client waiting for "scene title" never sees it, 2026-11-20)
            try
            {
                var manager = BattlePlugManager.Instance();
                if (manager != null && !InBattle)
                    sb.Append($"; battle manager up, not in battle ({manager.GetPlayerUnits()?.Length ?? 0} players, {manager.GetEnemyUnits()?.Length ?? 0} enemies)");
            }
            catch (Exception) { sb.Append("; battle manager not ready"); }   // (no exception name: test runners grep for those)
            try
            {
                var bc = Object.FindObjectOfType<BattleController>();
                if (bc != null) sb.Append($"; battle phase {bc.stateMachine?.Current}");
            }
            catch (Exception e) { sb.Append($"; battle phase ? ({e.GetType().Name})"); }
            if (InBattle)
            {
                var battle = BattlePlugManager.Instance();
                sb.Append("; players [" + string.Join(", ", (battle.GetPlayerUnits() ?? new BattlePlayerData[0]).Select(u => $"{Who(u)} {Hp(u)}")) + "]");
                sb.Append("; enemies [" + string.Join(", ", (battle.GetEnemyUnits() ?? new BattleEnemyData[0]).Select(u => $"{Who(u)} {Hp(u)}")) + "]");
                try { sb.Append($"; end judgment {battle.BattleEndJugment?.GetEndJugment()}"); }
                catch (Exception) { }
            }
            var script = Last.Interpreter.Integrator.Instance;
            if (MapScripts.MainCoreAlive(script))
            {
                // "map script", so a wait for a free field (`(?!.*; script )`) isn't held by it
                sb.Append(MapLongScript() ? $"; map script {script.scriptName}" : $"; script {script.scriptName}");
            }
            sb.Append($"; messages {(SkipMessages ? "skipped" : "shown")}");
            // the main game's sub-scene (Player: the player has the field); after "messages" so older patterns still match
            if (Scene() == "field") { var fs = FieldState(); if (fs != null) sb.Append($"; field state {fs}"); }
            foreach (var part in StateParts)
            {
                try { var s = part(); if (!string.IsNullOrEmpty(s)) sb.Append("; ").Append(s); }   // null: nothing to say now
                catch (Exception e) { sb.Append($"; ? ({e.GetType().Name})"); }
            }
            return sb.ToString();
        }

        public static string Who(BattleUnitData u)
        {
            if (u == null) return "-";
            try
            {
                var e = u.TryCast<BattleEnemyData>();
                if (e != null) return $"monster {e.MonsterMaster?.Id}";
                return u.GetOwnedCharacterData()?.Name ?? "?";
            }
            catch (Exception) { return "?"; }
        }

        public static string Hp(BattleUnitData u)
        {
            var p = u?.BattleUnitDataInfo?.Parameter;
            if (p == null) return "?";
            var text = $"{p.CurrentHP}/{p.ConfirmedMaxHp()}";
#if FF6_BUILD
            try
            {
                var list = u.BattleUnitDataInfo.GetConfirmedConditionType();
                if (list != null && list.Count > 0)
                {
                    var names = new List<string>();
                    foreach (var c in list) names.Add(c.ToString());
                    text += " {" + string.Join(" ", names) + "}";
                }
            }
            catch (Exception) { }
#endif
            return text;
        }

        // --- skipmsg: the script message instruction completes at once ------------------------------

        static void HookMessages(Harmony h)
        {
            var msg = Hooks.TypeByName("Last.Interpreter.Instructions.Message");
            var m = msg == null ? null : AccessTools.Method(msg, "Msg");
            if (m == null) { Kit.Info("[harness] no Message.Msg: skipmsg does nothing"); return; }
            try
            {
                h.Patch(m, prefix: new HarmonyMethod(typeof(Harness), nameof(Msg_Prefix)),
                    postfix: new HarmonyMethod(typeof(Harness), nameof(Msg_Postfix)));
                // a script that goes on under its own message waits for that one in an instruction of its own
                foreach (var name in new[] { "MsgFinishWait", "MsgWaitInput" })
                    if (AccessTools.Method(msg, name) is { } wait)
                        h.Patch(wait, prefix: new HarmonyMethod(typeof(Harness), nameof(MsgWait_Prefix)));
            }
            catch (Exception e) { Kit.Warn($"[harness] Message.Msg not hooked: {e.Message}"); }
        }

        // the script messages a plugin passes over without showing them: not in the log as said
        internal static Func<string, bool> UnsaidMessage;

        // a message whose words a plugin filled in while playing (a price, a reward's name): what it says now, else null
        public static Func<string, string> FilledMessage;

        // the message a script showed last: a menu without names has its question's own answers (HarnessStory)
        internal static string LastMessage;

        public static bool Msg_Prefix(Last.Interpreter.Core __0, ref int __result)
        {
            if (__0?.op?.sValues is { Length: > 0 } said && !string.IsNullOrEmpty(said[0])) LastMessage = said[0];
            if (!SkipMessages)
            {
                messageUp = true;
                return true;
            }
            if (logScriptMessages && __0?.op?.sValues is { Length: > 0 } values && UnsaidMessage?.Invoke(values[0]) != true)
                Kit.Info("[script message] " + values[0] + (FilledMessage?.Invoke(values[0]) is { } words ? " = " + words.Replace('\n', ' ') : ""));
            if (!messageUp) messageUp = BoxOpen();
            if (messageUp)
            {
                ConfirmMessage();
                return true;
            }
            __result = 0;
            return false;
        }

        // A box that was up when skipping came on: only the last message of a run closes it, and closing it is what lets
        // the field's people move again (a walk after a dropped box never ended: Zozo's bridge, Sabin at Gerad's). So
        // that run plays to its end, each page confirmed as soon as it waits for the button.
        // The same for a box a scene opened empty for its next line (the fight where Relm joins): a battle stands still while
        // a box is open.
        static bool messageUp;

        static bool BoxOpen()
        {
            try { return Last.Management.MessageWindowClient.Instance()?.IsPlaying() == true; }
            catch (Exception e) { Kit.Warn("[harness] skipmsg: " + e.Message); return false; }
        }

        // A box that stays up in a fight while lines are skipped: nobody is there to close it, and the fight waits for that.
        static float boxSince = -1f;

        static void CloseLeftBox()
        {
            if (!SkipMessages || !InBattle || !BoxOpen()) { boxSince = -1f; return; }
            float now = Time.realtimeSinceStartup;
            if (boxSince < 0f) boxSince = now;
            if (now - boxSince < 4f) { if (now - boxSince > 1f) ConfirmMessage(); return; }
            var box = Last.Management.MessageWindowClient.Instance();
            Kit.Info($"[harness] a message window nobody closes in a fight: shut (waits for a page {box.IsNewPageInputWaiting()}, for its end {box.IsEndWaiting()}, whole {box.IsCompleteMessage()})");
            box.Stop();
            boxSince = -1f;
        }

        static void ConfirmMessage()
        {
            try
            {
                var box = Last.Management.MessageWindowClient.Instance();
                if (box != null && (box.IsNewPageInputWaiting() || box.IsEndWaiting())) box.ExecutionInputAction();
            }
            catch (Exception e) { Kit.Warn("[harness] skipmsg: " + e.Message); }
        }

        public static bool MsgWait_Prefix(ref int __result)
        {
            if (!SkipMessages) return true;
            __result = Last.Interpreter.Core.Next;
            return false;
        }

        public static void Msg_Postfix(Last.Interpreter.Core __0, int __result)
        {
            if (messageUp && __result == Last.Interpreter.Core.Next && __0?.GetNextMnemonic() != "Msg") messageUp = false;
        }

        // --- battle log: every action as it's built, HP after each ------------------------------------
        // Actions are built by the game's own Serial.FF<n>.Calc.FunctionProvider (looked up by name).

        static readonly List<string> battleLog = new List<string>();

        static void HookBattleLog(Harmony h)
        {
            if (Game.Is(PrGame.FF6)) BattleActCreation.Observe(h, Act_Prefix);
            else
            {
                var provider = Hooks.TypeByName($"Serial.FF{(int)Game.Current}.Calc.FunctionProvider");
                var act = provider == null ? null : AccessTools.Method(provider, "CreateActFunction");
                if (act != null) Hooks.Patch(h, act, typeof(Harness), prefix: nameof(Act_Prefix));
                else Kit.Info("[harness] no FunctionProvider.CreateActFunction in this game: no action log");
            }
            var atb = Hooks.TypeByName("Last.Battle.BattleProgressATB");
            var end = atb == null ? null : AccessTools.Method(atb, "ActExectionEndDelegate");
            if (end != null) Hooks.Patch(h, end, typeof(Harness), postfix: nameof(ActEnd_Postfix));
        }

        public static void Note(string line)
        {
            line = $"[{Time.frameCount}] {line}";
            lock (battleLog)
            {
                battleLog.Add(line);
                if (battleLog.Count > 400) battleLog.RemoveAt(0);
            }
            FilmCue(line);
            Kit.Info($"[harness] {line}");
        }

        static string TakeLog()
        {
            lock (battleLog)
            {
                var text = battleLog.Count == 0 ? "(no actions)" : string.Join(" \\n ", battleLog);
                battleLog.Clear();
                return text;
            }
        }

        public static void Act_Prefix(BattleActData battleActData)
        {
            if (!Active || battleActData == null) return;
            try
            {
                var ids = new List<string>();
                if (battleActData.abilityList != null)
                    foreach (var a in battleActData.abilityList) if (a != null) ids.Add(a.Id.ToString());
                var targets = new List<string>();
                if (battleActData.TargetUnitDatas != null)
                    foreach (var t in battleActData.TargetUnitDatas) if (t != null) targets.Add($"{Who(t)} {Hp(t)}");
                Note($"{Who(battleActData.AttackUnitData)} uses ability [{string.Join(" ", ids)}] " +
                     $"(command {battleActData.Command?.Id}) on [{string.Join(", ", targets)}]");
            }
            catch (Exception e) { Note($"act: {e.GetType().Name}"); }
        }

#if FF6_BUILD
        public static void ActEnd_Postfix(BattleUnitData battleUnitData, bool isCounter)
#else
        public static void ActEnd_Postfix(BattleUnitData battleUnitData)
#endif
        {
            if (!Active) return;
#if FF4_BUILD || FF5_BUILD || FF6_BUILD
            HarnessFights.Acted();
#endif
            try
            {
                var battle = BattlePlugManager.Instance();
#if FF6_BUILD
                Note($"  after {Who(battleUnitData)}'s {(isCounter ? "counter" : "act")}: players [" +
#else
                Note($"  after {Who(battleUnitData)}'s act: players [" +
#endif
                     string.Join(", ", (battle?.GetPlayerUnits() ?? new BattlePlayerData[0]).Select(u => $"{Who(u)} {Hp(u)}")) + "]; enemies [" +
                     string.Join(", ", (battle?.GetEnemyUnits() ?? new BattleEnemyData[0]).Select(u => $"{Who(u)} {Hp(u)}")) + "]");
            }
            catch (Exception e) { Note($"act end: {e.GetType().Name}"); }
        }

        // --- the injected presses ---------------------------------------------------------------------

        static bool Is(Key key) => pressKey != IntPtr.Zero && key != null && (key.Pointer == pressKey || Array.IndexOf(pressWith, key.Pointer) >= 0);

        public static bool KeyDown_Prefix(Key key, ref bool __result)
        {
            if (!Is(key) || Time.frameCount != pressFrom) return true;
            __result = true;
            return false;
        }

        internal static bool IsHeld(Key key)
        {
            int f = Time.frameCount;
            return Is(key) && f >= pressFrom && f < pressUntil;
        }

        public static bool Key_Prefix(Key key, ref bool __result)
        {
            if (!IsHeld(key)) return true;
            __result = true;
            return false;
        }

        public static bool KeyUp_Prefix(Key key, ref bool __result)
        {
            if (!Is(key) || Time.frameCount != pressUntil) return true;
            __result = true;
            return false;
        }

        public static bool AnyDown_Prefix(ref bool __result)
        {
            if (pressKey == IntPtr.Zero || Time.frameCount != pressFrom) return true;
            __result = true;
            return false;
        }

        public static bool Any_Prefix(ref bool __result)
        {
            int f = Time.frameCount;
            if (pressKey == IntPtr.Zero || f < pressFrom || f >= pressUntil) return true;
            __result = true;
            return false;
        }

        public static bool AnyUp_Prefix(ref bool __result)
        {
            if (pressKey == IntPtr.Zero || Time.frameCount != pressUntil) return true;
            __result = true;
            return false;
        }
    }
}
