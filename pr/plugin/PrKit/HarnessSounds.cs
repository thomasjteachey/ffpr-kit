using System.Collections.Generic;
using System.Linq;
using HarmonyLib;
using Last.Management;
using Last.Management.Audio;
using AudioType = Last.Management.AudioType;

namespace PrKit
{
    // The harness's `sounds`: which songs and sounds the game itself started (its master ids), for a check that a scene is
    // heard as well as shown.
    //   sounds            the song that plays now, and what started since the last `sounds`: "bgm 26, se 157 (not started)"
    // The first call puts the hooks in and has nothing to tell. Each start, and each stop of a song, is a line of the
    // log too. Test runs only.
    public static class HarnessSounds
    {
        static readonly List<string> started = new List<string>();
        static Harmony harmony;

        public static void Register()
        {
            Harness.Register("sounds", _ => Run(), "sounds: the song that plays, and the songs and sounds the game started since the last call");
        }

        static string Run()
        {
            if (harmony == null)
            {
                harmony = new Harmony("prkit.sounds");
                Hooks.Patch(harmony, typeof(AudioManager), "PlaySe", typeof(HarnessSounds), null, nameof(Se),
                    new[] { typeof(int), typeof(float), typeof(float), typeof(float) });
                Hooks.Patch(harmony, typeof(AudioManager), "PlayOnStaticChannel", typeof(HarnessSounds), null, nameof(OnChannel),
                    new[] { typeof(AudioType), typeof(int), typeof(int), typeof(float), typeof(float), typeof(float), typeof(bool) });
                Hooks.Patch(harmony, typeof(AudioManager), "Stop", typeof(HarnessSounds), nameof(Stopping), null,
                    new[] { typeof(StaticChannelController), typeof(int), typeof(float), typeof(bool) });
            }
            var audio = AudioManager.Instance;
            string now = audio != null && audio.IsPlaying(BgmChannel.Primary) ? $"bgm {audio.GetPlayingBgmId(BgmChannel.Primary)} plays" : "no bgm plays";
            string since = started.Count == 0 ? "nothing" : string.Join(", ", started);
            started.Clear();
            return $"sounds: {now}; started: {since}";
        }

        public static void Se(int __0, int __result) => Note($"se {__0}", __result);

        public static void OnChannel(AudioType __0, int __1, int __result) => Note($"{__0.ToString().ToLowerInvariant()} {__1}", __result);

        public static void Stopping(AudioManager __instance, StaticChannelController __0, int __1)
        {
            int id = __instance.IsPlaying(__0, __1) ? __instance.GetPlayingAssetId(__0, __1) : 0;
            if (id > 0) Kit.Info($"[harness] stops {id} on channel {__1}");
        }

        static void Note(string what, int handle)
        {
            if (handle <= 0) what += " (not started)";
            started.Add(what);
            Kit.Info($"[harness] plays {what}");
        }
    }
}
