using System;
using Time = UnityEngine.Time;

namespace PrKit.Seeds
{
    // Practice mode: a seed mod's warps, boss refights and the like, for learning routes. Off until turned on on its page
    // (RunPages.Practice); turning it on makes the run a practice run for good (RunClock.Practice: the timer shows it,
    // LiveSplit gets nothing more, no best time, no race, the summary says so) until the next New Game. What's picked
    // waits until the menus are closed and the field is free.
    public sealed class RunPractice
    {
        public RunTimer Timer;
        public Func<bool> Free = () => RunTimer.MainState() == "Player";   // the field takes a warp or a battle now
        public Action CloseScreen = () => { };

        public bool On => Timer.Clock.Practice && Timer.Clock.Running;
        Action pending;
        public string PendingName { get; private set; }
        float pendingAt, freeSince = -1;
        public int Done;   // tests

        public void Do(string name, Action act)
        {
            pending = act;
            PendingName = name;
            pendingAt = Time.realtimeSinceStartup;
            freeSince = -1;
            Kit.Info($"{Timer.Tag} practice: {name} (once the menus are closed)");
            CloseScreen();
            Timer.Toast($"Practice: {name} once you close the menu");
        }

        public void Update()
        {
            if (pending == null) return;
            float now = Time.realtimeSinceStartup;
            if (!On || now - pendingAt > 120) { Kit.Info($"{Timer.Tag} practice: {PendingName} dropped"); pending = null; return; }
            if (Timer.ScreenOpen() || !Free()) { freeSince = -1; return; }
            if (freeSince < 0) { freeSince = now; return; }
            if (now - freeSince < 0.3f) return;
            var act = pending;
            pending = null;
            try { act(); Done++; Kit.Info($"{Timer.Tag} practice: {PendingName}"); }
            catch (Exception e) { Hooks.WarnOnce("practice", e); }
        }
    }
}
