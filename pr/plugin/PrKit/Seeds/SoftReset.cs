using System;
using System.Linq;
using BepInEx.Configuration;
using BattlePlugManager = Last.Battle.BattlePlugManager;
using Time = UnityEngine.Time;

namespace PrKit.Seeds
{
    // Soft reset for racers: hold L1+R1+Start+Select (Steam Deck: L1+R1+Menu+View) or F8 on the keyboard for half a
    // second and the game goes back to the title screen, where the seed's New Game is a press away. The game's own way
    // back (as the harness's title command): the screen fades out, MainGame's state becomes GotoTitle
    // (SubSceneManagerMainGame.State, as a game over does), and MainGame.GotoTitle() if the title isn't up 3 s later.
    // Never in a menu (where saves are made), a shop, the name entry or a load; the run timer carries on over the title
    // (RunTimer: a run counts on the title it left for).
    // The game leaves by the title only from a game over, so it doesn't clear up after a scene or a battle cut short: the
    // script would hold the interpreter and the next New Game's opening would never run. Leave() ends both.
    public sealed class SoftReset
    {
        public string Tag = "[run]";
        public Func<bool> On = () => true, ScreenOpen = () => false;
        public Func<double> Seconds = () => 0;    // the run's time, for the log
        public Action<string> Toast = _ => { };
        public Action AtTitle = () => { };        // the title is up after a reset: what the mod still had running ends here

        ConfigEntry<bool> enabledEntry;
        ConfigEntry<float> holdEntry;
        public bool TestHold;      // tests: the combo held
        public int Resets;         // this session's (tests)
        public string Last = "";   // what the last try did (tests)

        float heldSince = -1, asked = -1, sent = -1, nextTry;
        bool fired, blocking;
        float leaveBy = -1;        // at the title: the game left is still being unloaded until then at most
        string stateAtHold = "";

        // where a reset may start: not in a menu (saves), a shop, the name entry, a load or on the way out
        static readonly string[] Safe = { "Player", "Transport", "Message", "Event", "Battle", "Gimmick", "MiniGame", "ExpandMinimap", "GpsMenu", "FieldHelp" };

        public void Init(ConfigFile cfg)
        {
            enabledEntry = cfg.Bind("SoftReset", "Enabled", true,
                "Hold L1+R1+Start+Select (Steam Deck: L1+R1+Menu+View) or F8 to go back to the title screen (not in menus, shops or loads).");
            holdEntry = cfg.Bind("SoftReset", "HoldSeconds", 0.5f, "How long the soft reset's buttons are held.");
        }

        static bool Combo(out bool partial)
        {
            partial = false;
            bool on = false;
            try
            {
                var g = UnityEngine.InputSystem.Gamepad.current;
                if (g != null)
                {
                    bool lr = g.leftShoulder.isPressed && g.rightShoulder.isPressed;
                    bool st = g.startButton.isPressed, se = g.selectButton.isPressed;
                    partial = lr && (st || se);         // L+R alone is the battle's escape: left to the game
                    on = lr && st && se;
                }
                var k = UnityEngine.InputSystem.Keyboard.current;
                if (k != null && k.f8Key.isPressed) on = true;
            }
            catch (Exception) { }
            return on;
        }

        public void Update(bool onTitle)
        {
            if (!On()) return;
            float now = Time.realtimeSinceStartup;
            if (leaveBy >= 0 && (UnityEngine.Object.FindObjectOfType<MainGame>() == null || now >= leaveBy && onTitle)) Leave();
            if (asked >= 0) { Drive(now, onTitle); return; }
            bool combo = Combo(out bool partial) || TestHold;
            // while L+R and Start or Select are down the game doesn't see them (Start would open the menu)
            bool block = partial && !onTitle && !ScreenOpen() && (enabledEntry?.Value ?? true);
            if (block != blocking) { blocking = block; if (!ScreenOpen()) PadInput.Blocking = block; }
            if (onTitle || !(enabledEntry?.Value ?? true) || !combo) { heldSince = -1; fired = false; return; }
            if (fired) return;
            var state = RunTimer.MainState();
            if (heldSince < 0) { heldSince = now; stateAtHold = state; }
            if (now - heldSince < (holdEntry?.Value ?? 0.5f)) return;
            fired = true;
            if (ScreenOpen() || !Safe.Contains(stateAtHold) || !(Safe.Contains(state) || state == "Menu" && stateAtHold != "Menu"))
            {
                Last = $"refused ({state})";
                Kit.Info($"{Tag} soft reset: not now ({state})");
                Toast("Soft reset: not in a menu, a shop or a load");
                return;
            }
            asked = now; sent = -1;
            Last = $"asked ({state})";
            Kit.Info($"{Tag} soft reset: back to the title (from {state}; run {RunClock.Format(Seconds())})");
        }

        // what the game left behind of the run cut short: its script, and the battle flag
        void Leave()
        {
            leaveBy = -1;
            try
            {
                var script = MapScripts.EndAll();
                var battle = BattlePlugManager.Instance();
                bool fight = battle?.IsBattle() == true;
                if (fight) battle.isBattle = false;   // (its Clear() needs the battle's scene, gone by now; the next battle sets it all up)
                if (script != null || fight)
                    Kit.Info($"{Tag} soft reset: left behind and ended: {string.Join(", ", new[] { script == null ? null : "script " + script, fight ? "a battle" : null }.Where(x => x != null))}");
            }
            catch (Exception e) { Hooks.WarnOnce("soft-reset-leave", e); }
        }

        void Drive(float now, bool onTitle)
        {
            if (onTitle || UnityEngine.Object.FindObjectOfType<Last.UI.KeyInput.TitleWindowController>() != null)
            {
                Kit.Info($"{Tag} soft reset: at the title ({now - asked:0.0} s)");
                Last = "title";
                Resets++;
                asked = -1; leaveBy = now + 5;
                try { AtTitle(); } catch (Exception e) { Hooks.WarnOnce("soft-reset-title", e); }
                if (blocking) { blocking = false; if (!ScreenOpen()) PadInput.Blocking = false; }
                return;
            }
            if (now - asked > 60) { Kit.Warn($"{Tag} soft reset: no title after 60 s"); Last = "timeout"; asked = -1; return; }
            var mg = UnityEngine.Object.FindObjectOfType<MainGame>();
            if (mg == null) return;
            if (sent < 0)
            {
                sent = now; nextTry = now + 3;
                Time.timeScale = 1f;
                try { Il2CppSystem.Fade.FadeManager.Instance?.FadeOut(0.3f, new UnityEngine.Color(0, 0, 0, 1)); } catch (Exception) { }
                var change = typeof(MainGame).GetMethods(System.Reflection.BindingFlags.Instance | System.Reflection.BindingFlags.Public)
                    .FirstOrDefault(m => m.Name == "ChangeState" && m.GetParameters().Length >= 1 && m.GetParameters()[0].ParameterType.IsEnum);
                if (change != null)
                {
                    var ps = change.GetParameters();
                    var args = new object[ps.Length];
                    args[0] = Enum.Parse(ps[0].ParameterType, "GotoTitle");
                    for (int i = 1; i < ps.Length; i++) args[i] = ps[i].HasDefaultValue ? ps[i].DefaultValue : null;
                    try { change.Invoke(mg, args); } catch (Exception e) { Kit.Warn($"{Tag} soft reset: ChangeState: {e.InnerException?.Message ?? e.Message}"); }
                }
                return;
            }
            if (now >= nextTry)
            {
                nextTry = now + 5;   // and every 5 s after, until the title is up
                Kit.Info($"{Tag} soft reset: MainGame.GotoTitle()");
                var go = typeof(MainGame).GetMethod("GotoTitle", System.Reflection.BindingFlags.Instance | System.Reflection.BindingFlags.Public, null, Type.EmptyTypes, null);
                try { go?.Invoke(mg, null); } catch (Exception e) { Kit.Warn($"{Tag} soft reset: GotoTitle: {e.InnerException?.Message ?? e.Message}"); }
            }
        }
    }
}
