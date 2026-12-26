using System;
using System.Globalization;
using HarmonyLib;
using Last.Management;

namespace PrKit.Events
{
    // A scene's sound effects quieter than the player set them (SNES F6 82): SysCall "KIT:sound_volume <0-255> <seconds>".
    // The scripts' own SetVolume takes the player's MUSIC setting for the effects' category as well, so it can't put the
    // effects back to where they were. tools/event_translate.py ends every scene that lowers them with a 255.
    public static class SceneSounds
    {
        public const string Command = "KIT:sound_volume";

        public static void Enable(Harmony h, Func<bool> isActive)
        {
            if (SysCalls.Has(Command)) return;
            SysCalls.Register(h, Command, (args, mc) =>
            {
                if (mc != null && !mc.IsFirstClock()) return 0;
                if (args.Length > 0 && int.TryParse(args[0], out int level))
                    SetLevel(Math.Clamp(level, 0, 255) / 255f, args.Length > 1 && float.TryParse(args[1], NumberStyles.Float,
                             CultureInfo.InvariantCulture, out float s) ? Math.Max(0f, s) : 0f);
                return 0;
            }, isActive);
        }

        static void SetLevel(float level, float seconds)
        {
            try
            {
                float setting = Math.Clamp(SystemConfig.Instance().SeVolume / 10f, 0f, 1f);
                AudioManager.Instance?.SetVolume(AudioManager.SeadCategory.SE_Event, setting * level, seconds);
                if (TestRun.Running) Kit.Info($"[kit] scene sounds at {level:0.00} of {setting:0.00} over {seconds:0.00} s");
            }
            catch (Exception e) { Hooks.WarnOnce("SceneSounds.SetLevel", e); }
        }
    }
}
