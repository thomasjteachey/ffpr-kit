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
    }
}
