using System;
using System.Collections.Generic;
using HarmonyLib;
using Il2CppInterop.Runtime.InteropTypes.Arrays;
using Last.Battle;
using Last.Management;

namespace PrKit.Snes
{
    // Substitute recorded one-shot battle cues at the native SE dispatch. PCM is interleaved stereo.
    public static class RecordedBattleSounds
    {
        sealed class Voice
        {
            public short[] Samples;
            public int Offset;
            public float Left, Right;
        }

        static readonly List<Voice> voices = new List<Voice>();
        static readonly HashSet<int> muted = new HashSet<int>();
        static IReadOnlyDictionary<int, short[]> sounds;
        static WaveOutStream output;
        static int rate;
        static volatile float masterVolume = 1f, battleVolume = 1f;

        public static void Install(Harmony harmony, int sampleRate, IReadOnlyDictionary<int, short[]> clips)
        {
            if (clips == null || clips.Count == 0) return;
            sounds = clips;
            rate = sampleRate;
            var type = typeof(AudioManager);
            var patch = typeof(RecordedBattleSounds);
            Hooks.Patch(harmony, typeof(BattleUtility), nameof(BattleUtility.PlaySe), patch, prefix: nameof(Play),
                args: new[] { typeof(int), typeof(float) });
            Hooks.Patch(harmony, type, nameof(AudioManager.SetVolume), patch, postfix: nameof(SetVolume),
                args: new[] { typeof(AudioManager.SeadCategory), typeof(float), typeof(float) });
            // (by name: not every PR's AudioManager has it, and the kit compiles for each)
            Hooks.Patch(harmony, type, "SetMuteSe", patch, postfix: nameof(SetMuted));
        }

        public static bool Play(int __0, float __1)
        {
            if (muted.Contains(__0) || !sounds.TryGetValue(__0, out var pcm)) return true;
            try
            {
                if (TestRun.Running)
                {
                    Harness.Note($"[battle sound] SE {__0}, {pcm.Length / 2} frames at {rate} Hz");
                }
                else
                {
                    output ??= new WaveOutStream(rate, 512, 3, Render);
                    if (output.Error != null) return true;
                    float pan = Math.Clamp(__1, -1f, 1f);
                    lock (voices)
                        voices.Add(new Voice { Samples = pcm, Left = 1f - Math.Max(0f, pan), Right = 1f + Math.Min(0f, pan) });
                }
                return false;
            }
            catch (Exception e)
            {
                Hooks.WarnOnce("RecordedBattleSounds.Play", e);
                return true;
            }
        }

        public static void SetVolume(AudioManager.SeadCategory __0, float __1, bool __result)
        {
            if (!__result) return;
            if (__0 == AudioManager.SeadCategory.Master) masterVolume = __1;
            if (__0 == AudioManager.SeadCategory.SE_Battle) battleVolume = __1;
        }

        public static void SetMuted(Il2CppStructArray<int> __0)
        {
            muted.Clear();
            if (__0 == null) return;
            foreach (var id in __0) muted.Add(id);
        }

        static void Render(short[] buffer, int frames)
        {
            float gain = masterVolume * battleVolume;
            lock (voices)
            {
                for (int i = 0; i < frames * 2; i += 2)
                {
                    float left = 0, right = 0;
                    for (int j = voices.Count - 1; j >= 0; j--)
                    {
                        var voice = voices[j];
                        left += voice.Samples[voice.Offset++] * voice.Left;
                        right += voice.Samples[voice.Offset++] * voice.Right;
                        if (voice.Offset == voice.Samples.Length) voices.RemoveAt(j);
                    }
                    buffer[i] = (short)Math.Clamp(left * gain, short.MinValue, short.MaxValue);
                    buffer[i + 1] = (short)Math.Clamp(right * gain, short.MinValue, short.MaxValue);
                }
            }
        }
    }
}
