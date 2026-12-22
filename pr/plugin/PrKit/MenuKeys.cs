using System;
using System.Collections.Generic;
using HarmonyLib;
using Il2CppSystem.Input;
using UnityEngine;
using Device = Il2CppSystem.Input.KeyConfig.KeyValue.InputDeviceType;

namespace PrKit
{
    // Keys a mod's own cursor stops take from a game screen's input. A mod that adds stops of its
    // own to a PR menu (a mod's esper screen: the esper's name and the EL row around the game's spell
    // list) reads the keys itself and hides them from the screen while its stop has the hand:
    //
    //     MenuKeys.Apply(harmony);                                   // once
    //     // the screen's input update (e.g. WaitInputUpdate), prefix:
    //     MenuKeys.Begin();
    //     MenuKeys.Hide(Key.Down);                                   // ours this frame
    //     if (MenuKeys.Pressed(Key.Down)) { MenuKeys.Take(Key.Down); /* move to the game's row */ }
    //     // postfix:
    //     MenuKeys.End();
    //
    // Take, not Hide, when a press moves the hand between our stop and the game's cursor: a pad press
    // lasts several frames, and the game's cursor treats a key held past a frame it didn't see as a
    // new press (Deck 2026-12-04: Down from the esper's name to its first spell went on to the
    // second; Up from the EL row skipped a spell). A taken key stays hidden until it is released.
    // Pressed/Held read keyboard and pad and are never hidden from the mod itself.
    // When the game's cursor gets the hand back, set its Cursor.Index too: the screens' own select
    // calls (MagicStoneDetailsController.SelectAbilityDataContent) can move the hand and leave the
    // index, and the next press then lands on the row the hand already shows.
    public static class MenuKeys
    {
        static bool applied, reading, querying;
        static readonly List<Func<bool>> modalOwners = new();
        static int modalClosedFrame = -1;
        static readonly List<Key> heldAtModalClose = new();
        static readonly HashSet<string> hidden = new HashSet<string>();
        static readonly Dictionary<string, Key> taken = new Dictionary<string, Key>();
        static readonly HashSet<string> polled = new HashSet<string>();

        // the keys the screen asked for between Begin and End (a log line for a new screen)
        public static IEnumerable<string> Polled => polled;

        public static void Apply(Harmony h)
        {
            if (applied) return;
            applied = true;
            var il = typeof(InputListener);
            Hooks.Patch(h, il, "GetKeyDown", typeof(MenuKeys), postfix: nameof(Key_Postfix));
            Hooks.Patch(h, il, "GetKey", typeof(MenuKeys), postfix: nameof(Key_Postfix)); // held keys (cursor repeat)
        }

        // A modal overlay owns the same game-configured keys as the menu behind it.
        // The overlay reads through Pressed/Held so it still sees this input.
        public static void ApplyModal(Harmony h, Func<bool> ownsInput)
        {
            Apply(h);
            if (modalOwners.Count == 0)
                Hooks.Patch(h, typeof(InputListener), "GetKeyUp", typeof(MenuKeys), postfix: nameof(ModalKey_Postfix));
            modalOwners.Add(ownsInput);
        }

        public static void ModalClosed()
        {
            modalClosedFrame = Time.frameCount;
            heldAtModalClose.Clear();
            foreach (var key in Key.AllKeyData)
                if (Held(key)) heldAtModalClose.Add(key);
        }

        public static void UpdateModalRelease()
        {
            if (heldAtModalClose.Count == 0 || modalClosedFrame == Time.frameCount) return;
            heldAtModalClose.RemoveAll(key => !Held(key));
        }

        public static void ModalKey_Postfix(InputListener __instance, Key key, ref bool __result)
        {
            if (!__result || querying || modalOwners.Count == 0 || key == null || !Hooks.IsA<InputListener>(__instance)) return;
            try
            {
                if (modalClosedFrame == Time.frameCount || modalOwners.Exists(ownsInput => ownsInput()) ||
                    heldAtModalClose.Exists(held => held.Pointer == key.Pointer))
                    __result = false;
            }
            catch (Exception e) { Hooks.WarnOnce("MenuKeys modal", e); }
        }

        // The screen starts reading its input: forget last frame's hidden keys, keep taken ones still held.
        public static void Begin()
        {
            reading = true;
            hidden.Clear();
            if (taken.Count == 0) return;
            var released = new List<string>();
            foreach (var t in taken) if (!Held(t.Value)) released.Add(t.Key);
            foreach (var name in released) taken.Remove(name);
            foreach (var name in taken.Keys) hidden.Add(name);
        }

        public static void End() => reading = false;

        // Hidden from the screen until the next Begin.
        public static void Hide(Key key) { if (key != null) hidden.Add(key.Name); }

        // Hidden from the screen until released (and this frame).
        public static void Take(Key key)
        {
            if (key == null) return;
            hidden.Add(key.Name);
            taken[key.Name] = key;
        }

        public static bool Pressed(Key key)
        {
            var il = InputListener.Instance;
            if (key == null || il == null) return false;
            querying = true;
            try { return il.GetKeyDown(key, Device.KeyBoard, false, false) || il.GetKeyDown(key, Device.GamePad, false, false); }
            finally { querying = false; }
        }

        public static bool Held(Key key)
        {
            if (key == null) return false;
            if (Harness.Active && Harness.IsHeld(key)) return true;
            var il = InputListener.Instance;
            if (il == null) return false;
            querying = true;
            try { return il.GetKey(key, Device.KeyBoard, false) || il.GetKey(key, Device.GamePad, false); }
            finally { querying = false; }
        }

        public static void Key_Postfix(InputListener __instance, Key key, ref bool __result)
        {
            ModalKey_Postfix(__instance, key, ref __result);
            if (querying || !reading || key == null || !Hooks.IsA<InputListener>(__instance)) return;
            try
            {
                if (polled.Count < 32) polled.Add(key.Name);
                if (__result && hidden.Count > 0 && hidden.Contains(key.Name)) __result = false;
            }
            catch (Exception e) { Hooks.WarnOnce("MenuKeys.Key", e); }
        }
    }
}
