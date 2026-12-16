using System;
using System.Text;
using System.Text.RegularExpressions;
using HarmonyLib;
using Il2CppSystem.Input;
using Last.Message;
using UnityEngine;
using UnityEngine.UI;
using Device = Il2CppSystem.Input.KeyConfig.KeyValue.InputDeviceType;

namespace PrKit
{
    // Typewriter text: a message window's letters appear one by one, as in the original releases. The Pixel
    // Remasters show each page of a message window at once: MessageWindowManager.PlayingInit sets the window's
    // display index to the page's end (or its next wait tag), and the controller's own letter timer
    // (MessageWindowController.Play / UpdateController) is never started (decompiled, FF IV and FF VI; the same
    // classes in all three SNES-era games).
    //
    // While Current() is above 0, each new text the open window shows is typed out at that many letters a second.
    // The letters still to come stay in the label, drawn transparent (<color=#00000000> around each hidden run), so
    // every line wraps where it ends up and nothing moves as letters appear. A text that continues the last one (the
    // rest of a page after a wait tag) types only the new part.
    //
    // The manager itself runs as always: scripts turn timed pages from outside it (the FF VI opening's narration),
    // and holding its Update stranded such a page (tested). While letters are coming, only the keys it reads in its
    // Update (InputListener.AnyKeyDown, GetKeyDown) read as up; a press then shows the rest of the page instead of
    // turning it, and stays hidden from the manager until no key is down. The new-page arrow waits for the last
    // letter. A page the game turns or closes by itself ends its typing.
    public static class Typewriter
    {
        // what the mod sets: letters a second (0 = off, pages appear at once as the game draws them)
        public static Func<float> Current = () => 0f;

        // what happened (tests, logs)
        public static string Last = "";
        public static int Pages, Skipped;
        public static bool Typing => active;

        static bool applied, hooked;
        public static bool Hooked => hooked;

        static IntPtr textAt;               // the label being typed
        static string target = "";          // what the game put in it
        static string written = "";         // what the label holds after our last write
        static int shown, total;            // letters shown / in the text
        static float owed;                  // part of a letter's time already passed
        static bool active, waitRelease, heldAtStart, hiding, reading;
        static float releaseSince;
        static GameObject arrow;            // the new-page arrow we hid while letters were coming

        const float MaxStep = 0.1f;         // a long frame (a load) types at most this many seconds' worth
        const float ReleaseGiveUp = 2f;     // a key still down this long after a press finished a page is let through

        // Unity UI rich text tags (a '<' that starts none of them is a letter)
        static readonly Regex Tag = new Regex(@"<(/?)(b|i|size|color|material|quad)\b[^<>]*>",
            RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);

        public static bool Apply(Harmony h, string logTag = "[kit]")
        {
            if (applied) return hooked;
            applied = true;
            int n = 0;
            if (Hooks.Patch(h, typeof(MessageWindowManager), "Update", typeof(Typewriter),
                prefix: nameof(Update_Prefix), postfix: nameof(Update_Postfix))) n++;
            var il = typeof(InputListener);
            if (Hooks.Patch(h, il, nameof(InputListener.AnyKeyDown), typeof(Typewriter), postfix: nameof(Key_Postfix))) n++;
            if (Hooks.Patch(h, AccessTools.Method(il, nameof(InputListener.GetKeyDown), new[] { typeof(Key), typeof(Device), typeof(bool), typeof(bool) }),
                typeof(Typewriter), postfix: nameof(Key_Postfix))) n++;
            hooked = n == 3;
            Kit.Info($"{logTag} typewriter text: {n} of 3 hooks");
            return hooked;
        }

        static float Rate()
        {
            try { return Math.Max(0f, Current?.Invoke() ?? 0f); }
            catch (Exception) { return 0f; }
        }

        static MessageWindowView ViewOf(MessageWindowManager m) => m.currentWindowController?.view;

        // the manager's own key checks read as up while we hold its input
        public static void Key_Postfix(ref bool __result)
        {
            if (hiding && !reading) __result = false;
        }

        public static void Update_Prefix(MessageWindowManager __instance)
        {
            hiding = false;
            if (__instance == null) return;
            try
            {
                float rate = Rate();
                if (rate <= 0f)
                {
                    if (active) Finish(null);
                    waitRelease = false;
                    return;
                }
                if (waitRelease)
                {
                    releaseSince += Time.unscaledDeltaTime;
                    if (!KeyStillDown() || releaseSince >= ReleaseGiveUp) waitRelease = false;
                }
                if (active || __instance.isPlaying)
                {
                    var view = ViewOf(__instance);
                    var label = view?.MessageText;
                    if (label == null) active = false;
                    else
                    {
                        Notice(label);                           // a text set outside Update
                        if (active)
                        {
                            if (Pressed())
                            {
                                Skipped++;
                                Finish(label);
                                waitRelease = true;
                                releaseSince = 0f;
                                Last = $"page shown at once ({total} letter(s))";
                            }
                            else
                            {
                                owed += Math.Min(Time.unscaledDeltaTime, MaxStep) * rate;
                                int add = (int)owed;
                                owed -= add;
                                if (add > 0) Advance(label, add);
                            }
                        }
                    }
                }
                hiding = active || waitRelease;
            }
            catch (Exception e)
            {
                Hooks.WarnOnce("typewriter", e);
                active = false;
            }
        }

        // the game's Update may have put a new page in the label (start typing it now, so it never shows whole) or
        // shown the new-page arrow (keep it for the last letter)
        public static void Update_Postfix(MessageWindowManager __instance)
        {
            hiding = false;
            if (__instance == null || Rate() <= 0f) return;
            try
            {
                var view = ViewOf(__instance);
                var label = view?.MessageText;
                if (label != null) Notice(label);
                if (!active || view == null) return;
                var icon = view.newPageIcon;
                var go = icon == null ? null : icon.gameObject;
                if (go != null && go.activeSelf)
                {
                    go.SetActive(false);
                    arrow = go;
                }
            }
            catch (Exception e) { Hooks.WarnOnce("typewriter-page", e); active = false; }
        }

        static bool AnyKeyDown()
        {
            reading = true;
            try
            {
                var il = InputListener.Instance;
                return il != null && il.AnyKeyDown() || MenuKeys.Pressed(Key.Action);
            }
            finally { reading = false; }
        }

        // a key still down (a pad press reads as down for a few frames; Action held)
        static bool KeyStillDown()
        {
            if (AnyKeyDown()) return true;
            reading = true;
            try { return MenuKeys.Held(Key.Action); }
            finally { reading = false; }
        }

        // a press: down now, and not the one already down when the page began (the press that turned the last page
        // can still read as down for a few frames)
        static bool Pressed()
        {
            if (!heldAtStart) return AnyKeyDown();
            if (!KeyStillDown()) heldAtStart = false;
            return false;
        }

        // the label holds something we didn't write: the game's new text
        static void Notice(Text label)
        {
            string now = label.text ?? "";
            if (label.Pointer == textAt && now == written) return;
            bool continues = label.Pointer == textAt && target.Length > 0 && now.Length > target.Length
                && now.StartsWith(target, StringComparison.Ordinal);
            textAt = label.Pointer;
            target = now;
            written = now;
            total = Letters(now);
            if (!continues) { shown = 0; arrow = null; }        // a new page: the game sets its own arrow
            owed = 0f;
            bool was = active;
            active = false;
            if (total == 0 || shown >= total || !label.supportRichText)
            {
                if (was) ShowArrow();
                return;
            }
            active = true;
            heldAtStart = KeyStillDown();
            Pages++;
            Advance(label, 1);                                   // the first letter with the page, as on the SNES
        }

        static void Advance(Text label, int letters)
        {
            shown = Math.Min(total, shown + letters);
            Write(label);
            if (shown >= total)
            {
                active = false;
                ShowArrow();
                Last = $"typed {total} letter(s)";
            }
        }

        static void Finish(Text label)
        {
            shown = total;
            active = false;
            ShowArrow();
            if (label == null || label.Pointer != textAt) return;
            Write(label);
        }

        static void ShowArrow()
        {
            var go = arrow;
            arrow = null;
            try { if (go != null && go.Pointer != IntPtr.Zero && !go.activeSelf) go.SetActive(true); }
            catch (Exception e) { Hooks.WarnOnce("typewriter-arrow", e); }
        }

        static void Write(Text label)
        {
            string masked = Masked(target, shown);
            label.text = masked;
            written = label.text ?? masked;                      // as the label keeps it (another hook may restyle it)
        }

        // a letter: anything outside a tag but a line break (a break takes no time)
        static bool Counts(char c) => c != '\n' && c != '\r';

        public static int Letters(string text)
        {
            int n = 0, at = 0;
            foreach (Match m in Tag.Matches(text))
            {
                for (int i = at; i < m.Index; i++) if (Counts(text[i])) n++;
                at = m.Index + m.Length;
            }
            for (int i = at; i < text.Length; i++) if (Counts(text[i])) n++;
            return n;
        }

        // the text with its first `visible` letters drawn and the rest transparent; tags kept where they are
        public static string Masked(string text, int visible)
        {
            if (string.IsNullOrEmpty(text) || visible >= Letters(text)) return text ?? "";
            var sb = new StringBuilder(text.Length + 64);
            int left = visible, at = 0;
            foreach (Match m in Tag.Matches(text))
            {
                Run(sb, text, at, m.Index, ref left);
                sb.Append(m.Value);
                at = m.Index + m.Length;
            }
            Run(sb, text, at, text.Length, ref left);
            return sb.ToString();
        }

        static void Run(StringBuilder sb, string text, int from, int to, ref int left)
        {
            int i = from;
            while (i < to && (left > 0 || !Counts(text[i])))
            {
                if (Counts(text[i])) left--;
                sb.Append(text[i++]);
            }
            if (i >= to) return;
            sb.Append("<color=#00000000>").Append(text, i, to - i).Append("</color>");
        }
    }
}
