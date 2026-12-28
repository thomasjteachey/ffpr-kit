#if PRKIT_PORTS
using System;
using System.Collections.Generic;
using System.Linq;
using HarmonyLib;
using UnityEngine;
using UnityEngine.UI;

namespace PrKit
{
    // Numbers with more digits than the game's fields hold: level 149 showed as 14 and 14999 HP as 1499, because a Text wraps
    // what does not fit and hides the second line. A port whose limits go past the game's asks for it in its combat.json:
    //   "wide_numbers": true
    // A number of three digits stands out of its field (there is room beside a level); a longer one is written smaller, so
    // that it ends inside its own. Whatever fits stays as it is. Harness: `widenumbers`.
    public static class WideNumbers
    {
        public const string Setting = "wide_numbers";
        const int Least = 3, Shrinks = 4, Most = 200;

        sealed class Fitted
        {
            public int Size;                    // the field's own font size
            public HorizontalWrapMode Wrap;     // and its own way with what is too long
        }

        static readonly PortRule rule = new PortRule("wide numbers", Setting);
        static readonly Dictionary<IntPtr, Text> waiting = new Dictionary<IntPtr, Text>();
        static readonly Dictionary<IntPtr, Fitted> fitted = new Dictionary<IntPtr, Fitted>();
        static readonly Queue<string> last = new Queue<string>();
        static int count;

        public static string State => rule.State;

        public static void Start(Harmony h) => rule.Start(() =>
        {
            var setter = AccessTools.PropertySetter(typeof(Text), "text");
            if (setter == null || !Hooks.Patch(h, setter, typeof(WideNumbers), postfix: nameof(SetText_Postfix))) return "no Text.set_text hook";
            Harness.Register("widenumbers", a => $"wide numbers: {State}; {count} fields fitted, {waiting.Count} waiting; last: " + string.Join("; ", last),
                "widenumbers: the fields that got a number too long for them");
            return null;
        });

        // how many digits a number alone has ("14999", "149", " 842/14999": the longest); 0 for any other text
        internal static int Digits(string s)
        {
            if (s == null || s.Length > 24) return 0;
            int most = 0, run = 0;
            foreach (char c in s)
            {
                if (c >= '0' && c <= '9') { most = Math.Max(most, ++run); continue; }
                if (c != ' ' && c != '/' && c != ',') return 0;
                run = 0;
            }
            return most;
        }

        // the font size at which a text of this width ends inside its field
        internal static int SizeFor(int size, float need, float room) =>
            need <= room || need <= 0 ? size : Math.Max(size / 2, (int)(size * room / need));

        static void SetText_Postfix(Text __instance, string __0)
        {
            try
            {
                if (__instance == null || (fitted.Count == 0 && (__0 == null || __0.Length < Least))) return;
                var at = __instance.Pointer;
                if (Digits(__0) >= Least || fitted.ContainsKey(at)) waiting[at] = __instance;
            }
            catch (Exception e) { Hooks.WarnOnce("wide-numbers", e); }
        }

        // every frame, from the plugin's runner: a field has its size once its window is laid out
        public static void Update()
        {
            if (waiting.Count == 0) return;
            foreach (var (at, text) in waiting.ToArray())
            {
                if (text != null && !text.isActiveAndEnabled && waiting.Count <= Most) continue;
                waiting.Remove(at);
                if (text == null) { fitted.Remove(at); continue; }
                if (text.isActiveAndEnabled) Fit(at, text);
            }
        }

        static void Fit(IntPtr at, Text text)
        {
            if (fitted.TryGetValue(at, out var own))
            {
                text.fontSize = own.Size;
                text.horizontalOverflow = own.Wrap;
            }
            int digits = Digits(text.text);
            float room = text.rectTransform.rect.width, need = text.preferredWidth;
            if (digits < Least || room <= 1 || need <= room + 0.5f || text.resizeTextForBestFit) return;
            if (own == null) fitted[at] = own = new Fitted { Size = text.fontSize, Wrap = text.horizontalOverflow };
            if (own.Wrap == HorizontalWrapMode.Overflow) return;   // the game lets it stand out itself
            text.horizontalOverflow = HorizontalWrapMode.Overflow;
            if (digits >= Shrinks) text.fontSize = SizeFor(own.Size, need, room);
            count++;
            last.Enqueue($"{text.name} \"{text.text}\" {need:0} in {room:0}: size {own.Size} -> {text.fontSize}");
            while (last.Count > 12) last.Dequeue();
        }
    }
}
#endif
