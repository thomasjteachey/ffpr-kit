using System;
using System.Collections.Generic;
using System.Text;
using HarmonyLib;
using UnityEngine;
using UnityEngine.UI;

namespace PrKit
{
    // Element icons inside a line of text, as SNES mods draw them in descriptions (e.g. Fire = one fire icon, Fira two,
    // Cure 2 "Cures HP" + two Holy icons). The PR's Text draws no pictures (IconTextView is one leading Image + a Text),
    // so a message carries a tag, <EL_Fire>, which this swaps for blank space on the way into a Text (Text.set_text),
    // and draws the game's own attribute icon (UIResourceLoader's AttributeIconSpriteList) over that space, placed with
    // the Text's own layout (a TextGenerator run with its settings). Text without a tag costs one IndexOf.
    //
    //   TextIcons.Apply(harmony, "a mod");   // once
    //   TextIcons.LateUpdate();                        // every frame (the plugin's runner)
    //
    // Tags: <EL_Fire> <EL_Ice> <EL_Bolt> <EL_Earth> <EL_Water> <EL_Poison> (= <EL_Dark>) <EL_Holy> <EL_Wind>, the PR's
    // attributes 1-8. An unknown name, or no sprite yet, leaves the space blank. Harness "texticons" reports.
    public static class TextIcons
    {
        const string Open = "<EL_";
        const char Filler = ' ';   // no-break space: the icon's room, kept on one line with its neighbours
        public static int Fillers = 2;  // per icon (FF6's menu font: two characters ~ one line high)
        public static float Scale = 1.3f;   // icon size against the line height (the sprites have a transparent margin)

        // element name -> the PR's attribute id
        static readonly Dictionary<string, int> Ids = new Dictionary<string, int>(StringComparer.OrdinalIgnoreCase)
        {
            ["Fire"] = 1, ["Ice"] = 2, ["Bolt"] = 3, ["Lightning"] = 3, ["Thunder"] = 3, ["Earth"] = 4, ["Water"] = 5,
            ["Poison"] = 6, ["Dark"] = 6, ["Holy"] = 7, ["Wind"] = 8,
        };
        // attribute id -> UIResourceLoader.AttributeIconList's key (seen 2026-11-29: Flame = UI_FF6_AttributeIcon01,
        // Water 02, Ice 03, Thunder 04, Poison 05, Ground 06, Wind 07, holy 08; "<key>_gray" 09-16, the unlit ones)
        static readonly string[] ListKeys = { null, "Flame", "Ice", "Thunder", "Ground", "Water", "Poison", "holy", "Wind" };

        sealed class Icon { public int Index; public int Id; public int Room = Fillers; public Image Image; }
        sealed class Entry
        {
            public Text Text;
            public string Source, Shown;   // the text as set (with tags), as shown (tags -> fillers)
            public readonly List<Icon> Icons = new List<Icon>();
            public Vector2 Size = new Vector2(-1, -1);
            public bool Placed;
        }
        static readonly Dictionary<IntPtr, Entry> entries = new Dictionary<IntPtr, Entry>();
        static readonly Dictionary<int, Sprite> sprites = new Dictionary<int, Sprite>();
        static float nextSpriteTry;
        static string modName;
        public static int Tagged { get; private set; }
        public static int Drawn { get; private set; }

        // Menu code that adds a hint to a rendered description must read its tags,
        // not the filler spaces currently held by Unity's Text component.
        public static string SourceText(Text text)
        {
            if (text == null) return null;
            return entries.TryGetValue(text.Pointer, out var e) && e.Shown == text.text
                ? e.Source : text.text;
        }

        public static bool Apply(Harmony h, string mod)
        {
            if (modName != null) return true;
            modName = mod ?? "kit";
            var setter = AccessTools.PropertySetter(typeof(Text), "text");
            bool ok = setter != null && Hooks.Patch(h, setter, typeof(TextIcons), prefix: nameof(SetText_Prefix));
            Kit.Info($"[text icons] {modName}: Text.set_text hook {(ok ? "in" : "NOT in")}");
            Harness.Register("texticons", Report,
                "texticons [sprites]: tagged texts / icons drawn; sprites: the game's attribute icon sprite names");
            return ok;
        }

        // <EL_x> -> Fillers no-break spaces; the icons' character indexes remembered for the Text
        static void SetText_Prefix(Text __instance, ref string value)
        {
            try
            {
                if (__instance == null) return;
                if (value == null || value.IndexOf(Open, StringComparison.Ordinal) < 0)
                {
                    if (entries.Count > 0 && entries.TryGetValue(__instance.Pointer, out var old)) Clear(old);
                    return;
                }
                // the same text again (some screens set their help line every frame): the icons stay as they are
                if (entries.TryGetValue(__instance.Pointer, out var same) && same.Source == value && same.Shown != null)
                {
                    value = same.Shown;
                    return;
                }
                var sb = new StringBuilder(value.Length + 8);
                var icons = new List<Icon>();
                int room = FillersFor(__instance);
                string source = value;
                int i = 0;
                while (i < value.Length)
                {
                    int at = value.IndexOf(Open, i, StringComparison.Ordinal);
                    int end = at < 0 ? -1 : value.IndexOf('>', at);
                    if (at < 0 || end < 0) { sb.Append(value, i, value.Length - i); break; }
                    sb.Append(value, i, at - i);
                    string name = value.Substring(at + Open.Length, end - at - Open.Length);
                    icons.Add(new Icon { Index = sb.Length, Id = Ids.TryGetValue(name, out int id) ? id : 0, Room = room });
                    sb.Append(Filler, room);
                    i = end + 1;
                }
                value = sb.ToString();
                if (!entries.TryGetValue(__instance.Pointer, out var e))
                    entries[__instance.Pointer] = e = new Entry { Text = __instance };
                Clear(e);
                e.Source = source;
                e.Shown = value;
                e.Icons.AddRange(icons);
                Tagged++;
            }
            catch (Exception ex) { Kit.Warn($"[text icons] set_text: {ex.Message}"); }
        }

        // How many fillers make about a line's height of room in this Text's font: two in FF6's menu font, more where
        // the space is narrow (a mod's SNES menu fonts: a 3-pixel space on an 8-pixel em, where two spaces left
        // the Holy icon over "HP" and "dmg" in Cure's battle help, Deck shot 2026-12-04).
        static readonly HashSet<string> loggedFonts = new HashSet<string>();

        // Icons are sized on the letters, not the line: a pixel face's line can be twice its letters' height
        // (a mod's Famicom font: Bolt's icon three letters tall, Deck shot 2026-12-04).
        const float Visible = 1.3f;   // the icon's drawn part against a capital letter's height

        // height of a capital M's glyph in these settings (no best fit: the size given), 0 if it can't be measured
        static float CapHeight(TextGenerationSettings s, GameObject context)
        {
            s.resizeTextForBestFit = false;
            s.horizontalOverflow = HorizontalWrapMode.Overflow;
            s.verticalOverflow = VerticalWrapMode.Overflow;
            var gen = new TextGenerator();
            if (!gen.PopulateWithErrors("M", s, context)) return 0;
            var verts = gen.GetVerticesArray();
            if (verts == null || verts.Length < 4) return 0;
            float lo = float.MaxValue, hi = float.MinValue;
            foreach (var v in verts) { lo = Math.Min(lo, v.position.y); hi = Math.Max(hi, v.position.y); }
            return hi > lo ? hi - lo : 0;
        }

        static int FillersFor(Text text)
        {
            try
            {
                var s = text.GetGenerationSettings(Vector2.zero);
                s.horizontalOverflow = HorizontalWrapMode.Overflow;
                s.verticalOverflow = VerticalWrapMode.Overflow;
                s.resizeTextForBestFit = false;
                var gen = new TextGenerator();
                float space = (gen.GetPreferredWidth("M" + new string(Filler, 8) + "M", s) - gen.GetPreferredWidth("MM", s)) / 8f;
                float line = gen.GetPreferredHeight("M", s);
                float cap = CapHeight(s, text.gameObject);
                // the icon is drawn about Visible x the capital height; its room about as wide (two in FF6's font, as before)
                float want = cap > 0 ? cap * Visible : line;
                int n = space <= 0.01f || want <= 0.01f ? Fillers : Mathf.Clamp(Mathf.CeilToInt(want / space - 0.15f), Fillers, 6);
                string font = text.font != null ? text.font.name : "?";
                if (loggedFonts.Add($"{font}:{text.fontSize}"))
                    Kit.Info($"[text icons] font '{font}' size {text.fontSize}: space {space:0.0}, line {line:0.0}, capital {cap:0.0} -> {n} fillers an icon");
                return n;
            }
            catch (Exception ex) { Kit.Warn($"[text icons] fillers: {ex.Message}"); return Fillers; }
        }

        static void Clear(Entry e)
        {
            foreach (var ic in e.Icons)
                if (ic.Image != null) UnityEngine.Object.Destroy(ic.Image.gameObject);
            e.Icons.Clear();
            e.Shown = e.Source = null;
            e.Placed = false;
        }

        static List<IntPtr> dead = new List<IntPtr>();

        public static void LateUpdate()
        {
            if (entries.Count == 0) return;
            try
            {
                dead.Clear();
                foreach (var kv in entries)
                {
                    var e = kv.Value;
                    if (e.Text == null) { dead.Add(kv.Key); continue; }
                    if (e.Shown == null || e.Icons.Count == 0) continue;
                    if (!e.Text.isActiveAndEnabled) continue;
                    var size = e.Text.rectTransform.rect.size;
                    if (e.Placed && size == e.Size) continue;
                    if (e.Text.text != e.Shown) { Clear(e); continue; }   // set some other way since
                    if (Place(e)) { e.Placed = true; e.Size = size; }
                }
                foreach (var p in dead) entries.Remove(p);
            }
            catch (Exception ex) { Kit.Warn($"[text icons] {ex.Message}"); }
        }

        static bool Place(Entry e)
        {
            var text = e.Text;
            var rt = text.rectTransform;
            var gen = new TextGenerator();
            var settings = text.GetGenerationSettings(rt.rect.size);
            if (!gen.PopulateWithErrors(e.Shown, settings, text.gameObject)) return false;
            var chars = gen.GetCharactersArray();
            var lines = gen.GetLinesArray();
            if (chars == null || lines == null || lines.Length == 0) return false;
            float unit = text.pixelsPerUnit > 0 ? 1f / text.pixelsPerUnit : 1f;
            // the letters' size as drawn (best fit shrinks them below the Text's own size)
            var capSettings = settings;
            if (settings.resizeTextForBestFit && gen.fontSizeUsedForBestFit > 0) capSettings.fontSize = gen.fontSizeUsedForBestFit;
            float cap = CapHeight(capSettings, text.gameObject);
            int drawn = 0;
            foreach (var ic in e.Icons)
            {
                int last = ic.Index + ic.Room;   // the character after the icon's room
                if (ic.Index >= chars.Length) continue;
                var sprite = SpriteFor(ic.Id);
                if (sprite == null) continue;
                int li = 0;
                for (int l = 0; l < lines.Length; l++) if (lines[l].startCharIdx <= ic.Index) li = l;
                float x0 = chars[ic.Index].cursorPos.x;
                float x1 = last < chars.Length && chars[last].cursorPos.x > x0 ? chars[last].cursorPos.x
                           : x0 + chars[ic.Index].charWidth * ic.Room;
                float top = lines[li].topY, h = lines[li].height;
                // about Visible capitals tall, never taller than the line or wider than its room
                // (the sprite's transparent margin is what Scale makes up for)
                float side = Math.Min(h, x1 - x0) * Scale;
                if (cap > 0) side = Math.Min(side, cap * Visible * Scale);
                if (ic.Image == null)
                {
                    var go = new GameObject("kit text icon");
                    go.layer = text.gameObject.layer;
                    var irt = go.AddComponent<RectTransform>();
                    irt.SetParent(rt, false);
                    ic.Image = go.AddComponent<Image>();
                    ic.Image.raycastTarget = false;
                    ic.Image.preserveAspect = true;
                }
                ic.Image.sprite = sprite;
                var r = ic.Image.rectTransform;
                // generator space: the Text's local space around its pivot, in pixels (y up, topY the line's top)
                r.anchorMin = r.anchorMax = rt.pivot;
                r.pivot = new Vector2(0.5f, 0.5f);
                r.sizeDelta = new Vector2(side, side) * unit;
                r.anchoredPosition = new Vector2((x0 + x1) / 2f, top - h / 2f) * unit;
                ic.Image.gameObject.SetActive(true);
                drawn++;
            }
            Drawn += drawn;
            return drawn == e.Icons.Count || drawn > 0;
        }

        // the game's attribute icon for an id: AttributeIconList (element key -> sprite name), then
        // AttributeIconSpriteList (sprite name -> sprite; filled once the UI assets are in), looked for at most every 5 s
        static Sprite SpriteFor(int id)
        {
            if (id <= 0 || id >= ListKeys.Length) return null;
            if (sprites.TryGetValue(id, out var s) && s != null) return s;
            if (Time.realtimeSinceStartup < nextSpriteTry) return null;
            nextSpriteTry = Time.realtimeSinceStartup + 5f;
#if FF6_BUILD
            // FF IV's and FF V's UIResourceLoader has no AttributeIconSpriteList: there the tag's space stays blank
            try
            {
                var loader = Last.UI.UIResourceLoader.Instance();
                var names = loader?.AttributeIconList;
                var list = loader?.AttributeIconSpriteList;
                if (names != null && list != null)
                    foreach (var kv in names)
                        for (int n = 1; n < ListKeys.Length; n++)
                            if (string.Equals(kv.Key, ListKeys[n], StringComparison.OrdinalIgnoreCase) && !sprites.ContainsKey(n)
                                && list.ContainsKey(kv.Value) && list[kv.Value] != null)
                                sprites[n] = list[kv.Value];
            }
            catch (Exception ex) { Kit.Warn($"[text icons] sprites: {ex.Message}"); }
#endif
            return sprites.TryGetValue(id, out s) ? s : null;
        }

        static string Report(string[] a)
        {
            if (a.Length > 0 && a[0] == "sprites")
            {
                var sb = new StringBuilder("texticons sprites:");
                try
                {
                    var loader = Last.UI.UIResourceLoader.Instance();
                    if (loader?.AttributeIconList != null)
                        foreach (var kv in loader.AttributeIconList) sb.Append($" list[{kv.Key}]={kv.Value}");
#if FF6_BUILD
                    if (loader?.AttributeIconSpriteList != null)
                        foreach (var kv in loader.AttributeIconSpriteList) sb.Append($" sprite[{kv.Key}]={kv.Value?.name}");
#endif
                    foreach (var sp in Resources.FindObjectsOfTypeAll<Sprite>())
                        if (sp != null && sp.name != null && sp.name.Contains("AttributeIcon")) sb.Append($" loaded={sp.name}");
                }
                catch (Exception ex) { sb.Append(" error: " + ex.Message); }
                return sb.ToString();
            }
            var live = new StringBuilder();
            foreach (var e in entries.Values)
            {
                if (e.Text == null || e.Shown == null || e.Icons.Count == 0) continue;
                int shown = 0;
                foreach (var ic in e.Icons) if (ic.Image != null && ic.Image.gameObject.activeInHierarchy) shown++;
                live.Append($" | {e.Text.gameObject.name}: {shown}/{e.Icons.Count} icons, placed {e.Placed}, " +
                            $"active {e.Text.isActiveAndEnabled}, \"{e.Shown.Replace(Filler, '_')}\"");
            }
            return $"texticons: {Tagged} tagged sets, {Drawn} icons drawn, {sprites.Count} sprites{live}";
        }
    }
}
