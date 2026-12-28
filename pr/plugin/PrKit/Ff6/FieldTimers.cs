using System;

namespace PrKit.Ff6
{
    // The shared field timers (PrKit.FieldTimers) under the name FF VI plugins built before they were shared use.
    public static class FieldTimers
    {
        public static string Last => PrKit.FieldTimers.Last;
        public static string Tag { get => PrKit.FieldTimers.Tag; set => PrKit.FieldTimers.Tag = value; }
        public static void Enable(HarmonyLib.Harmony h, Func<bool> isActive) => PrKit.FieldTimers.Enable(h, isActive);
        public static string Start(string[] a) => PrKit.FieldTimers.Start(a);
        public static string Reset(string[] a) => PrKit.FieldTimers.Reset(a);
        public static int SecondsLeft(int n) => PrKit.FieldTimers.SecondsLeft(n);
        public static void Update() => PrKit.FieldTimers.Update();
        public static void OnGUI() => PrKit.FieldTimers.OnGUI();

        // A party that falls in a battle against a field's clock: the game takes the clock away, as before a game over (and
        // its call throws while the battle is still up), but for the fights whose loss is not the end, a list of its own
        // (Current.s_NotStopTimerParty, the soldiers at the banquet). With `goesOn` true every such fight is one of those.
        static Func<bool> lossGoesOn;

        public static void KeepOnLoss(HarmonyLib.Harmony h, Func<bool> goesOn)
        {
            lossGoesOn = goesOn;
            Hooks.Patch(h, typeof(Last.Interpreter.Instructions.SystemCall.Current), "RemoveTimerFromBattleLose",
                typeof(FieldTimers), prefix: nameof(RemoveTimer_Prefix));
        }

        public static bool RemoveTimer_Prefix(ref int __result)
        {
            if (!lossGoesOn()) return true;
            __result = 0;
            return false;
        }
    }
}
