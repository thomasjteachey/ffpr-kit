using System;
using HarmonyLib;
using Last.Data.User;
using Last.Management;
using UnityEngine;

namespace PrKit.Ff6
{
    public static class PlaytimeLimit
    {
        const int NativeLimit = 99 * 3600 + 59 * 60;
        static int limit;

        public static void Apply(Harmony harmony, int seconds)
        {
            if (seconds <= NativeLimit) return;
            limit = seconds;
            Hooks.Patch(harmony, typeof(MainGame), "Update", typeof(PlaytimeLimit),
                prefix: nameof(BeforeUpdate), postfix: nameof(AfterUpdate));
        }

        public readonly record struct Frame(UserSaveData Save, double NextTime);

        public static void BeforeUpdate(out Frame __state)
        {
            __state = default;
            var save = UserDataManager.Instance()?.saveData;
            if (save == null) return;
            // MainGame adds unscaled frame time after processing field and menu actions.
            double next = save.playTime + Time.unscaledDeltaTime;
            if (next > NativeLimit) __state = new Frame(save, next);
        }

        public static void AfterUpdate(Frame __state)
        {
            if (__state.Save == null) return;
            var current = UserDataManager.Instance()?.saveData;
            if (current == null || current.Pointer != __state.Save.Pointer || current.playTime != NativeLimit)
                return;
            current.playTime = Math.Min(limit, __state.NextTime);
        }
    }
}
