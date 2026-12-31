using System;
using System.Collections.Generic;
using HarmonyLib;
using UnityEngine;
using UnityEngine.UI;
using DamageView = Last.Battle.ViewDamageEntity;
using Service = System.ValueTuple<System.Func<bool>, System.Func<string, int, bool>, System.Action<UnityEngine.UI.Text>,
    System.Func<int, string>, System.Func<System.ValueTuple<int, int, int, string>>>;

namespace PrKit
{
    // Numbers with more digits than the games have places for, in a mod whose limits go past theirs. Each half is asked for:
    //  * Damage: a damage number is drawn into its prefab's children, one digit each, and there are five (the game stops with
    //    an exception at the sixth digit): a longer one gets copies of the last child. The number's one animation moves the
    //    children by their names, so a copy does what the digit before it does, a digit's step further on. Their color is
    //    the number's one material, and the whole number goes at once.
    //  * Fields: a Text wraps what doesn't fit its field and hides it (level 149 showed as 14, 14999 HP as 1499). A number of
    //    four digits or more is written smaller, so that it ends inside its field; one of three stands out of it (there is
    //    room beside a level). Whatever fits stays as it is.
    // Every plugin compiles its own copy of the kit: the first one that asks owns the hooks, and the others reach it through
    // the AppDomain, so no number gets its digits, or a field its size, twice. A port asks in its combat.json:
    //   "wide_numbers": true
    // Harness: `widenumbers`.
    public static class WideNumbers
    {
        const string ServiceKey = "pr.wide-numbers.v1";
        const int Places = 4;         // so many digits fit every damage number and HP field
        const int Most = 200;         // fields waiting for their window

        // every damage number shows all its digits; false when the game's method can't be hooked
        public static bool Damage(Harmony h) => Shared(h).Item1();

        // `who` (this mod) wants numbers from so many digits on fitted into their fields; 0: not any more, and a field gets its
        // own size back with the next number that fits. The hook on every text goes in with the first wish. False without it.
        public static bool Fields(Harmony h, int digits, string who = null) => Shared(h).Item2(who ?? Kit.ModName, digits);

        // Before another font goes on a field, or comes off: the field gets its own size and wrapping back, which that font
        // starts from. The number is fitted again in the new font, in the same frame.
        public static void Release(Text text) => Found()?.Item3(text);

        // since the start, whoever owns the hooks: damage numbers that got more digits, those digits, fields written smaller
        public static (int Grown, int Digits, int Shrunk, string Last) Done => Found()?.Item5() ?? (0, 0, 0, "none");

        // (tests) every number on the screen of so many digits: its field, its drawn width, and its font and size
        public static string Measure(int digits) => (Found()?.Item4 ?? MeasureFields)(digits);

        static Service? service;

        static Service? Found() => service ??= AppDomain.CurrentDomain.GetData(ServiceKey) as Service?;

        static Service Shared(Harmony h)
        {
            var d = AppDomain.CurrentDomain;
            lock (d)
            {
                if (Found() is { } found) return found;
                harmony = h;
                Service own = (DrawDigits, Wish, LetGo, MeasureFields, Count);
                d.SetData(ServiceKey, own);
                service = own;
            }
            Harness.Register("widenumbers", a => a.Length > 0 && a[0] == "fields"
                    ? "widenumbers fields: " + Measure(a.Length > 1 && int.TryParse(a[1], out int digits) ? digits : Places)
                    : $"wide numbers: {(digitsHook == false || textHook == false ? "a hook is missing" : "hooked")} in {Kit.ModName}; {grown} grown by {added} digits, " +
                      $"{shrunk} written smaller, {waiting.Count} waiting, last {last}; " +
                      $"fields: {(wishes.Count == 0 ? "nobody asks" : string.Join(", ", wishes))}",
                "widenumbers [fields [N]]: the numbers too long for their places; every number on the screen of N (4) digits or more, measured against its field");
            return service.Value;
        }

        // ---- the owner's side

        static Harmony harmony;
        static bool? digitsHook, textHook;
        static Canvas.WillRenderCanvases beforeDrawing;
        static int grown, added, shrunk;
        static string last = "none";

        static (int, int, int, string) Count() => (grown, added, shrunk, last);

        // Every frame, after the animations and once Unity has laid the windows out, before it draws them: what is placed and
        // fitted here is right in the first picture that shows it.
        static void WatchDrawing()
        {
            if (beforeDrawing != null) return;
            beforeDrawing = (Action)BeforeDrawing;
            Canvas.add_willRenderCanvases(beforeDrawing);
        }

        static void BeforeDrawing()
        {
            try { Follow(); }
            catch (Exception e) { Hooks.WarnOnce("wide-numbers.follow", e); }
            try { FitWaiting(); }
            catch (Exception e) { Hooks.WarnOnce("wide-numbers.fit", e); }
        }

        // ---- damage numbers

        sealed class Copy { public Transform Digit, Before, BeforeThat; }
        static readonly List<Copy> copies = new List<Copy>();   // of the numbers on the screen

        static bool DrawDigits() =>
            digitsHook ??= Hooks.Patch(harmony, typeof(DamageView), "CreateDamagePrefab", typeof(WideNumbers), postfix: nameof(CreateDamagePrefab_Postfix));

        public static void CreateDamagePrefab_Postfix(DamageView __instance)
        {
            try
            {
                int digits = WideNumberRules.Digits(__instance.damageValue_);
                if (digits <= Places) return;
                var slots = __instance.prefab != null ? __instance.prefab.transform : null;
                if (slots == null || slots.childCount < 2 || digits <= slots.childCount) return;
                while (slots.childCount < digits)
                {
                    int n = slots.childCount;
                    var copy = UnityEngine.Object.Instantiate(slots.GetChild(n - 1).gameObject, slots, false).transform;
                    copies.Add(new Copy { Digit = copy, Before = slots.GetChild(n - 1), BeforeThat = slots.GetChild(n - 2) });
                    added++;
                }
                grown++;
                Follow();
                WatchDrawing();
            }
            catch (Exception e) { Hooks.WarnOnce("wide-numbers.digits", e); }
        }

        static void Follow()
        {
            for (int i = 0; i < copies.Count; i++)
            {
                var c = copies[i];
                if (c.Digit == null || c.Before == null || c.BeforeThat == null) { copies.RemoveAt(i--); continue; }
                Vector3 at = c.Before.localPosition, step = at - c.BeforeThat.localPosition;
                c.Digit.localPosition = new Vector3(at.x + step.x, at.y, at.z);
                c.Digit.localScale = c.Before.localScale;
            }
        }

        // ---- fields

        // a field's own size and wrapping, and what it was last fitted for (the battle writes its numbers every frame)
        sealed class Own { public int Id, Font, Size, FittedSize; public bool Ours; public HorizontalWrapMode Wrap; public string Shown; public float Room; }

        static readonly Dictionary<string, int> wishes = new Dictionary<string, int>();   // who -> from how many digits
        static int least;                                                                 // the lowest of them, 0: nobody asks
        static readonly Dictionary<IntPtr, Text> waiting = new Dictionary<IntPtr, Text>();
        static readonly Dictionary<IntPtr, Own> fitted = new Dictionary<IntPtr, Own>();

        static bool Wish(string who, int digits)
        {
            if (digits <= 0) wishes.Remove(who);
            else wishes[who] = digits;
            least = 0;
            foreach (int wish in wishes.Values) if (least == 0 || wish < least) least = wish;
            if (least > 0 && textHook == null)
            {
                textHook = Hooks.Patch(harmony, AccessTools.PropertySetter(typeof(Text), "text"), typeof(WideNumbers), postfix: nameof(SetText_Postfix));
                if (textHook == true)
                {
                    Hooks.Patch(harmony, AccessTools.PropertySetter(typeof(Text), "font"), typeof(WideNumbers), postfix: nameof(SetFont_Postfix));
                    WatchDrawing();
                }
            }
            return textHook ?? digits <= 0;
        }

        public static void SetText_Postfix(Text __instance, string __0)
        {
            try
            {
                if (fitted.Count == 0 && (least == 0 || __0 == null || __0.Length < least)) return;
                var at = __instance.Pointer;
                if ((least > 0 && WideNumberRules.Longest(__0) >= least) || fitted.ContainsKey(at)) waiting[at] = __instance;
            }
            catch (Exception e) { Hooks.WarnOnce("wide-numbers.text", e); }
        }

        // (the game's own font choice in its Config)
        public static void SetFont_Postfix(Text __instance)
        {
            try
            {
                if (fitted.Count > 0 && fitted.ContainsKey(__instance.Pointer)) waiting[__instance.Pointer] = __instance;
            }
            catch (Exception e) { Hooks.WarnOnce("wide-numbers.font", e); }
        }

        static void LetGo(Text text)
        {
            if (fitted.Count == 0 || !fitted.Remove(text.Pointer, out var own) || own.Id != text.GetInstanceID()) return;
            if (own.Ours)
            {
                if (text.fontSize == own.FittedSize) text.fontSize = own.Size;
                text.horizontalOverflow = own.Wrap;
            }
            waiting[text.Pointer] = text;
        }

        static void FitWaiting()
        {
            if (waiting.Count == 0) return;
            foreach (var (at, text) in new List<KeyValuePair<IntPtr, Text>>(waiting))
            {
                if (text != null && !text.isActiveAndEnabled && waiting.Count <= Most) continue;
                waiting.Remove(at);
                if (text == null) fitted.Remove(at);
                else if (text.isActiveAndEnabled) Fit(at, text);
            }
        }

        static int FontOf(Text text) => text.font is { } font ? font.GetInstanceID() : 0;

        static void Fit(IntPtr at, Text text)
        {
            string shown = text.text;
            float room = text.rectTransform.rect.width;
            if (room <= 1) return;
            int id = text.GetInstanceID();
            if (!fitted.TryGetValue(at, out var own) || own.Id != id)   // (a new field can stand where a destroyed one did)
                fitted[at] = own = new Own { Id = id, Size = text.fontSize, Wrap = text.horizontalOverflow };
            else if (own.Shown == shown && own.Room == room && own.FittedSize == text.fontSize && own.Font == FontOf(text)) return;
            else
            {
                if (text.fontSize == own.FittedSize) text.fontSize = own.Size;
                else own.Size = text.fontSize;                          // the game or an interface style resized it
                if (own.Ours) text.horizontalOverflow = own.Wrap;
                own.Ours = false;
            }
            int digits = WideNumberRules.Longest(shown);
            float need = text.preferredWidth;
            // (a field that may stand out by itself is left alone)
            if (digits >= (least > 0 ? least : Places) && need > room + 0.5f && own.Wrap == HorizontalWrapMode.Wrap && !text.resizeTextForBestFit)
            {
                text.horizontalOverflow = HorizontalWrapMode.Overflow;
                if (digits >= Places)
                {
                    int size = WideNumberRules.SizeFor(own.Size, need, room);
                    text.fontSize = size;
                    // (letters are drawn in whole pixels, so a smaller size isn't always narrower by as much)
                    while (size > own.Size / 2 && text.preferredWidth > room + 0.5f) text.fontSize = --size;
                }
                own.Ours = true;
                shrunk++;
                last = $"{text.name} \"{shown}\" {need:0} in {room:0}: size {own.Size} -> {text.fontSize}";
            }
            (own.Shown, own.Room, own.FittedSize, own.Font) = (shown, room, text.fontSize, FontOf(text));
            text.Rebuild(CanvasUpdate.PreRender);   // its letters in this frame's picture, not the next one's
        }

        static string MeasureFields(int digits)
        {
            var rows = new List<string>();
            int seen = 0, over = 0;
            foreach (var text in UnityEngine.Object.FindObjectsOfType<Text>())
            {
                if (text == null || !text.isActiveAndEnabled || WideNumberRules.Longest(text.text) < digits) continue;
                seen++;
                float room = text.rectTransform.rect.width, left = float.MaxValue, right = float.MinValue;
                var letters = text.cachedTextGenerator;
                var corners = letters.GetVerticesArray();
                // (Unity leaves the letters that don't fit out, or puts them on a second line; its own fit is right to a pixel)
                int drawn = 0;
                for (int i = 0; i + 3 < corners.Length; i += 4)
                    if (corners[i + 1].position.x > corners[i].position.x)
                    {
                        drawn++;
                        left = Math.Min(left, corners[i].position.x);
                        right = Math.Max(right, corners[i + 1].position.x);
                    }
                float width = drawn == 0 ? 0 : (right - left) / text.pixelsPerUnit;
                int wanted = 0;
                foreach (char c in text.text) if (c != ' ' && c != '\n') wanted++;
                bool bad = width > room + 1.1f / text.pixelsPerUnit || drawn < wanted || letters.lineCount > 1;
                if (bad) over++;
                rows.Add($"{(bad ? "OUT OF ROOM " : "")}{text.transform.parent?.name}/{text.name} \"{text.text}\" {width:0.#} in {room:0.#}, {drawn} of {wanted} letters, {letters.lineCount} line(s), " +
                         $"{text.font?.name} {(text.resizeTextForBestFit ? $"{text.resizeTextMinSize}-{text.resizeTextMaxSize}: {letters.fontSizeUsedForBestFit}" : text.fontSize.ToString())}, {text.horizontalOverflow}");
            }
            return $"{seen} numbers of {digits} digits or more, {over} out of room: {string.Join("; ", rows)}";
        }

#if PRKIT_PORTS
        // ---- a port's wish

        public const string Setting = "wide_numbers";
        const int PortDigits = 3;   // (level 149)

        static readonly PortRule rule = new PortRule("wide numbers", Setting);

        public static string State => rule.State;

        public static void Start(Harmony h) => rule.Start(() =>
        {
            bool digits = Damage(h), fields = Fields(h, PortDigits, "port");
            return !fields ? "no Text.set_text hook" : !digits ? "no CreateDamagePrefab hook" : null;
        });
#endif
    }
}
