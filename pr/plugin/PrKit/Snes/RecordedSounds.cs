using System;
using System.Collections.Generic;
using System.IO;
using System.Text.Json;
using System.Text.Json.Serialization;
using HarmonyLib;
using Il2CppInterop.Runtime.InteropTypes.Arrays;
using Last.Battle;
using Last.Management;
using Last.Management.Audio;

namespace PrKit.Snes
{
    // Sound effects the game has no asset for: a mod's own SNES sounds, recorded from its ROM (tools/recorded_sounds.py
    // writes recorded_sounds.json and the stereo PCM beside it), or a replacement for one of the game's. They play where
    // the game would play the id: in battle, from an event script (PlaySE, StopSE), or as a looping environment sound
    // (PlayEnvSe, StopEnvSe).
    public static class RecordedSounds
    {
        public const string File = "recorded_sounds.json";
        const int FirstHandle = 0x40000000;      // the game's own handles count up from 1

        public sealed class Clip
        {
            [JsonPropertyName("file")] public string File { get; set; }
            [JsonPropertyName("loop")] public int LoopFrom { get; set; } = -1;      // the frame an endless sound goes back to
            [JsonPropertyName("own")] public bool Own { get; set; }                 // no sound of the game's to fall back on
            public short[] Samples;
        }

        public enum Bus { Battle, Event, Environment }

        // One sound being played. Pure state: the tests run it without the game.
        public sealed class Voice
        {
            public Clip Clip;
            public Bus Bus;
            public int Handle, Channel, Frame, FadeFrames = -1, FadeLeft;
            public float Left = 1f, Right = 1f;
            public bool Paused;

            public void Fade(int frames)
            {
                if (FadeFrames >= 0) return;
                FadeFrames = Math.Max(1, frames);
                FadeLeft = FadeFrames;
            }

            // adds the voice's next frame; false once it is over
            public bool Next(float gain, ref float left, ref float right)
            {
                if (Paused) return true;
                var pcm = Clip.Samples;
                if (FadeFrames >= 0) { if (FadeLeft-- <= 0) return false; gain *= FadeLeft / (float)FadeFrames; }
                left += pcm[Frame * 2] * Left * gain;
                right += pcm[Frame * 2 + 1] * Right * gain;
                if (++Frame * 2 < pcm.Length) return true;
                if (Clip.LoopFrom < 0) return false;
                Frame = Clip.LoopFrom;
                return true;
            }
        }

        static readonly List<Voice> voices = new List<Voice>();
        static readonly HashSet<int> muted = new HashSet<int>();
        static Dictionary<int, Clip> sounds = new Dictionary<int, Clip>();
        static WaveOutStream output;
        static int rate, handles = FirstHandle;
        static bool installed;
        static volatile float master = 1f, battle = 1f, scene = 1f;

        // Reads folder/recorded_sounds.json. -> how many sounds it holds
        public static int Load(Harmony harmony, string folder)
        {
            string path = Path.Combine(folder, File);
            if (!System.IO.File.Exists(path)) return 0;
            using var document = JsonDocument.Parse(System.IO.File.ReadAllText(path));
            var clips = document.RootElement.GetProperty("sounds").Deserialize<Dictionary<int, Clip>>();
            if (clips.Count == 0) return 0;
            int hz = document.RootElement.GetProperty("sample_rate").GetInt32();
            if (hz < 8000 || hz > 96000) throw new InvalidDataException("recorded sounds: a sample rate of " + hz);
            foreach (var clip in clips.Values)
            {
                if (Path.GetFileName(clip.File) != clip.File) throw new InvalidDataException("recorded sounds: a file outside the folder");
                clip.Samples = Pcm(System.IO.File.ReadAllBytes(Path.Combine(folder, clip.File)), clip);
            }
            rate = hz;
            sounds = clips;
            if (!installed) Install(harmony);
            installed = true;
            return clips.Count;
        }

        public static short[] Pcm(byte[] bytes, Clip clip)
        {
            if (bytes.Length == 0 || bytes.Length % 4 != 0) throw new InvalidDataException("recorded sounds: not stereo PCM: " + clip.File);
            if (clip.LoopFrom >= bytes.Length / 4) throw new InvalidDataException("recorded sounds: loops past its end: " + clip.File);
            var pcm = new short[bytes.Length / 2];
            Buffer.BlockCopy(bytes, 0, pcm, 0, bytes.Length);
            return pcm;
        }

        static void Install(Harmony harmony)
        {
            var type = typeof(AudioManager);
            var patch = typeof(RecordedSounds);
            var channel = typeof(StaticChannelController);
            Hooks.Patch(harmony, typeof(BattleUtility), nameof(BattleUtility.PlaySe), patch, prefix: nameof(PlayInBattle),
                args: new[] { typeof(int), typeof(float) });
            Hooks.Patch(harmony, type, nameof(AudioManager.PlaySe), patch, prefix: nameof(PlaySe),
                args: new[] { typeof(int), typeof(float), typeof(float), typeof(float) });
            Hooks.Patch(harmony, type, "PlayOnStaticChannel", patch, prefix: nameof(PlayOnChannel),
                args: new[] { typeof(AudioType), typeof(int), typeof(int), typeof(float), typeof(float), typeof(float), typeof(bool) });
            Hooks.Patch(harmony, type, "Stop", patch, prefix: nameof(StopSound), args: new[] { typeof(int), typeof(float) });
            Hooks.Patch(harmony, type, "Stop", patch, prefix: nameof(StopChannel),
                args: new[] { channel, typeof(int), typeof(float), typeof(bool) });
            Hooks.Patch(harmony, type, "Suspend", patch, prefix: nameof(SuspendChannel), args: new[] { channel, typeof(int), typeof(float) });
            Hooks.Patch(harmony, type, "Resume", patch, prefix: nameof(ResumeChannel), args: new[] { channel, typeof(int), typeof(float) });
            Hooks.Patch(harmony, type, "SuspendDriver", patch, prefix: nameof(SuspendDriver));
            Hooks.Patch(harmony, type, "ResumeDriver", patch, prefix: nameof(ResumeDriver));
            Hooks.Patch(harmony, type, nameof(AudioManager.SetVolume), patch, postfix: nameof(SetVolume),
                args: new[] { typeof(AudioManager.SeadCategory), typeof(float), typeof(float) });
            // (by name: not every PR's AudioManager has it, and the kit compiles for each)
            Hooks.Patch(harmony, type, "SetMuteSe", patch, postfix: nameof(SetMuted));
        }

        // -> true: ours plays it (or it has no other), and the game's own doesn't
        static bool Start(int id, Bus bus, float pan, int channel, out int handle)
        {
            handle = 0;
            if (!sounds.TryGetValue(id, out var clip) || muted.Contains(id)) return false;
            handle = handles++;
            if (TestRun.Running)
            {
                Harness.Note($"[recorded sound] {bus} {id}, {clip.Samples.Length / 2} frames at {rate} Hz"
                             + (clip.LoopFrom >= 0 ? $", loops from {clip.LoopFrom}" : "") + (pan != 0 ? $", pan {pan:0.00}" : ""));
                return true;
            }
            output ??= new WaveOutStream(rate, 512, 3, Render);
            if (output.Error != null) return clip.Own;
            pan = Math.Clamp(pan, -1f, 1f);
            lock (voices)
                voices.Add(new Voice { Clip = clip, Bus = bus, Handle = handle, Channel = channel,
                                       Left = 1f - Math.Max(0f, pan), Right = 1f + Math.Min(0f, pan) });
            return true;
        }

        public static bool PlayInBattle(int __0, float __1)
        {
            try { return !Start(__0, Bus.Battle, __1, -1, out _); }
            catch (Exception e) { Hooks.WarnOnce("RecordedSounds.Battle", e); return true; }
        }

        public static bool PlaySe(int __0, float __3, ref int __result)
        {
            try
            {
                if (!Start(__0, Bus.Event, __3, -1, out int handle)) return true;
                __result = handle;
                return false;
            }
            catch (Exception e) { Hooks.WarnOnce("RecordedSounds.PlaySe", e); return true; }
        }

        public static bool PlayOnChannel(AudioManager __instance, AudioType __0, int __1, int __2, float __5, ref int __result)
        {
            if (__0 != AudioType.ENV) return true;
            try
            {
                End(v => v.Channel == __2, 0f);           // the channel's next sound takes the place of ours
                if (!sounds.ContainsKey(__1)) return true;
                __instance.Stop(__instance.envSeChannel, __2, 0f, false);
                if (!Start(__1, Bus.Environment, __5, __2, out int handle)) return true;
                __result = handle;
                return false;
            }
            catch (Exception e) { Hooks.WarnOnce("RecordedSounds.PlayOnChannel", e); return true; }
        }

        public static bool StopSound(int __0, float __1)
        {
            if (__0 < FirstHandle) return true;
            End(v => v.Handle == __0, __1);
            return false;
        }

        public static void StopChannel(AudioManager __instance, StaticChannelController __0, int __1, float __2)
        {
            if (Environment(__instance, __0)) End(v => v.Channel == __1, __2);
        }

        public static void SuspendChannel(AudioManager __instance, StaticChannelController __0, int __1) => Pause(__instance, __0, __1, true);
        public static void ResumeChannel(AudioManager __instance, StaticChannelController __0, int __1) => Pause(__instance, __0, __1, false);
        public static void SuspendDriver() { if (output != null) output.Paused = true; }
        public static void ResumeDriver() { if (output != null) output.Paused = false; }

        static void Pause(AudioManager am, StaticChannelController c, int channel, bool on)
        {
            if (!Environment(am, c)) return;
            lock (voices) foreach (var v in voices) if (v.Channel == channel) v.Paused = on;
        }

        static bool Environment(AudioManager am, StaticChannelController c)
        {
            try { return c != null && am?.envSeChannel != null && am.envSeChannel.Pointer == c.Pointer; }
            catch (Exception e) { Hooks.WarnOnce("RecordedSounds.Environment", e); return false; }
        }

        static void End(Predicate<Voice> which, float seconds)
        {
            lock (voices) foreach (var v in voices) if (which(v)) { v.Paused = false; v.Fade((int)(seconds * rate)); }
        }

        public static void SetVolume(AudioManager.SeadCategory __0, float __1, bool __result)
        {
            if (!__result) return;
            if (__0 == AudioManager.SeadCategory.Master) master = __1;
            if (__0 == AudioManager.SeadCategory.SE_Battle) battle = __1;
            if (__0 == AudioManager.SeadCategory.SE_Event) scene = __1;
        }

        public static void SetMuted(Il2CppStructArray<int> __0)
        {
            muted.Clear();
            if (__0 == null) return;
            foreach (var id in __0) muted.Add(id);
        }

        static void Render(short[] buffer, int frames)
        {
            float inBattle = master * battle, inScene = master * scene;
            lock (voices)
            {
                for (int i = 0; i < frames * 2; i += 2)
                {
                    float left = 0, right = 0;
                    for (int j = voices.Count - 1; j >= 0; j--)
                        if (!voices[j].Next(voices[j].Bus == Bus.Battle ? inBattle : inScene, ref left, ref right)) voices.RemoveAt(j);
                    buffer[i] = (short)Math.Clamp(left, short.MinValue, short.MaxValue);
                    buffer[i + 1] = (short)Math.Clamp(right, short.MinValue, short.MaxValue);
                }
            }
        }
    }
}
