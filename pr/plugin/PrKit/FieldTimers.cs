using System;
using UnityEngine;
using FieldState = Last.Management.SubSceneManagerMainGame.State;

namespace PrKit
{
    // Field timers: the SNES games' event commands that count time down, then start an event (FF VI's A0 / A1, FF V's D1,
    // D7 / 7C). The PR has a timer of its own (SetTimer), but it starts one of the room's script files by name, so a port
    // whose event isn't one of those needs these. The porters write them as SysCalls (tools/event_translate.py
    // Translator.timer_command, tools/ff5_events.py timer_ops):
    //   KIT:timer_start <n> <frames> <flags> <script>   timer n (0-3) runs <frames> SNES frames (60 a second); when it
    //                                                    runs out, <script> (the translated expiry event, one of the
    //                                                    current map's scripts) starts as soon as no script runs
    //   KIT:timer_reset <n>                              timer n stops without its script (A1 n)
    // <flags>: 0x10-0x40 (any of them) shows the time left on screen (the long, timed escapes; short timers that move an
    // NPC have none): FF VI's own flag bits, in the last byte of A0 tt tt yy yy zz.
    // Timers run on the game's clock (Time.deltaTime: pause stops them) and are not saved; a game that is loaded or begun
    // starts with none (Clear).
    // A plugin opts in once with FieldTimers.Enable(harmony, () => modActive) and calls Update() every frame and
    // OnGUI() from its OnGUI. A mod with its own SysCall names can call Start/Reset/SecondsLeft directly.
    public static class FieldTimers
    {
        public const string StartCommand = "KIT:timer_start", ResetCommand = "KIT:timer_reset";
        const int Count = 4;
        static readonly double[] left = new double[Count];   // seconds; <= 0 off
        static readonly string[] script = new string[Count];
        static readonly bool[] shown = new bool[Count];
        static readonly bool[] due = new bool[Count];
        static GUIStyle style;
        static (int Frame, EventType Pass) drawn = (-1, EventType.Ignore);
        static Func<bool> active = () => true;
        static bool enabled;
        public static string Last = "";
        public static string Tag = "[kit]";   // log prefix (a mod's own name for its timers)

        public static void Enable(HarmonyLib.Harmony h, Func<bool> isActive)
        {
            if (enabled) return;
            enabled = true;
            active = isActive ?? (() => true);
            SysCalls.Register(h, StartCommand, (args, mc) =>
            {
                var line = Start(args);
                Hooks.NoteOnce($"kit-timer-start-{(args.Length > 0 ? args[0] : "")}", () => $"{Tag} {StartCommand}: {line}");
                return 0;
            }, active);
            SysCalls.Register(h, ResetCommand, (args, mc) => { Reset(args); return 0; }, active);
        }

        public static string Start(string[] a)
        {
            if (a.Length < 4 || !int.TryParse(a[0], out int n) || n < 0 || n >= Count || !int.TryParse(a[1], out int frames))
                return Last = $"bad timer_start {string.Join(" ", a)}";
            int flags = Num(a[2]);
            left[n] = Math.Max(frames, 1) / 60.0;
            script[n] = a[3];
            shown[n] = (flags & 0x70) != 0;
            due[n] = false;
            return Last = $"timer {n}: {left[n]:0.0} s, then {script[n]}{(shown[n] ? " (on screen)" : "")}";
        }

        public static string Reset(string[] a)
        {
            if (a.Length < 1 || !int.TryParse(a[0], out int n) || n < 0 || n >= Count) return Last = "bad timer_reset";
            left[n] = 0;
            due[n] = false;
            return Last = $"timer {n} reset";
        }

        // every timer off, without its script (a save was loaded, or a new game began)
        public static void Clear()
        {
            Array.Clear(left, 0, Count);
            Array.Clear(due, 0, Count);
        }

        public static int SecondsLeft(int n) => n >= 0 && n < Count && left[n] > 0 ? (int)Math.Ceiling(left[n]) : 0;

        static int Num(string s) =>
            s.StartsWith("0x", StringComparison.OrdinalIgnoreCase) ? Convert.ToInt32(s.Substring(2), 16)
            : int.TryParse(s, out int v) ? v : Convert.ToInt32(s, 16);

        // a timer's script "<kind>:<arg>" starts through Starters[kind] (e.g. an event VM's own event address) instead of
        // as a script of the current map; the starter returns null when it started, else why not
        public static readonly System.Collections.Generic.Dictionary<string, Func<string, string>> Starters =
            new System.Collections.Generic.Dictionary<string, Func<string, string>>(StringComparer.Ordinal);
        static int updatedFrame = -1;

        static string StartScript(string s)
        {
            int c = s.IndexOf(':');
            return c > 0 && Starters.TryGetValue(s.Substring(0, c), out var run) ? run(s.Substring(c + 1)) : MapScripts.Start(s);
        }

        // once a frame (several callers may pump it)
        public static void Update()
        {
            if (!active() || Time.frameCount == updatedFrame) return;
            updatedFrame = Time.frameCount;
            for (int n = 0; n < Count; n++)
            {
                if (left[n] > 0)
                {
                    left[n] -= Time.deltaTime;
                    if (left[n] <= 0) { left[n] = 0; due[n] = true; }
                }
                if (!due[n] || MapScripts.Busy) continue;
                // A timer can reach zero between rooms or during a battle. Wait until the
                // field can accept an event and resolve it against the room the party is in.
                var field = UnityEngine.Object.FindObjectOfType<global::MainGame>();
                if (field?.eventProcedure == null || field.eventProcedure.runAction != null ||
                    field.CurrentState<FieldState>() != FieldState.Player) continue;
                due[n] = false;
                var why = StartScript(script[n]);
                int k = n;
                if (why == null) Kit.Info($"{Tag} timer {k} ran out: {script[k]} started");
                else Kit.Warn($"{Tag} timer {k} ran out: {why}");
                Last = $"timer {n} ran out: {why ?? script[n] + " started"}";
            }
        }

        public static void OnGUI()
        {
            if (!enabled || !active()) return;
            // several callers may draw it (a plugin, and the kit's FeatureHost): once for each of Unity's GUI events
            var pass = (Time.frameCount, Event.current?.type ?? EventType.Ignore);
            if (pass == drawn) return;
            drawn = pass;
            for (int n = 0; n < Count; n++)
            {
                if (left[n] <= 0 || !shown[n]) continue;
                if (style == null)
                {
                    style = new GUIStyle();
                    style.alignment = TextAnchor.UpperRight;
                    style.normal.textColor = Color.white;
                }
                style.fontSize = Math.Max(16, Screen.height / 28);
                int s = (int)Math.Ceiling(left[n]);
                var text = $"{s / 60:00}:{s % 60:00}";
                var r = new Rect(Screen.width * 0.70f, Screen.height * 0.03f, Screen.width * 0.27f, style.fontSize * 1.5f);
                GUI.Box(r, "");
                GUI.Label(new Rect(r.x, r.y + style.fontSize * 0.2f, r.width - style.fontSize * 0.4f, r.height), text, style);
                break;   // one on screen, as the SNES shows one
            }
        }
    }
}
