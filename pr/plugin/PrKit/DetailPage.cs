using System;
using System.Collections.Generic;
using System.Linq;
using HarmonyLib;
using UnityEngine;
using UnityEngine.UI;
using MenuKey = Il2CppSystem.Input.Key;
using UiText = UnityEngine.UI.Text;

namespace PrKit
{
    // The keys of a window that one press opens from a game screen's hook and that then reads its own keys in the plugin's
    // Update. A gamepad button counts as "down" from one InputSystemManager.Update to the next, not for one Time.frameCount:
    // the game's screens read it after that update, and the plugin's Update can come before it, so the press that opened a
    // window would close it again on the next frame. A key that is down when the window opens or closes counts again only
    // once it has been let go.
    public sealed class FreshKeys
    {
        readonly List<MenuKey> spent = new List<MenuKey>();

        // the window has just opened or closed
        public void Spend()
        {
            spent.Clear();
            foreach (var key in MenuKey.AllKeyData) if (MenuKeys.Held(key)) spent.Add(key);
        }

        // once a frame, before Pressed, whether the window is open or not
        public void Update()
        {
            if (spent.Count > 0) spent.RemoveAll(key => !MenuKeys.Held(key));
        }

        public bool Pressed(MenuKey key) => !(key != null && spent.Exists(s => s.Pointer == key.Pointer)) && MenuKeys.Pressed(key);
    }

    // A page over a menu that tells everything about the thing under the hand: a title, two columns of numbers, rows of name and
    // words, notes, a list at the foot and a text. Any of the usual keys closes it; the menu behind it reads none meanwhile.
    // The menus that open it are the game's (Ff4/DetailMenus.cs) and what a page says is the mod's data.
    //
    //   DetailPage.Apply(harmony);            once
    //   DetailPage.Open(controller, page);    over the menu that component belongs to
    //   DetailPage.Tick();                    every frame
    public static class DetailPage
    {
        public sealed class Page
        {
            public string Title = "", FootTitle = "", Foot = "", Text = "";
            public readonly List<(string Name, string Value)> Left = new(), Right = new(), Rows = new();
            public readonly List<string> Notes = new();
        }

        const float TextShare = 31f / 1080f;       // of the canvas height
        static readonly Color NameColor = new Color(0.66f, 0.85f, 1f);

        static readonly FreshKeys keys = new FreshKeys();
        static Component owner;
        static GameObject layer;
        static RectTransform window;
        static UiText font;
        static Page shown;
        static int openedFrame;
        static float size, pad, width, y;
        static bool applied;

        public static bool IsOpen => shown != null;

        public static void Apply(Harmony harmony)
        {
            if (applied) return;
            applied = true;
            MenuKeys.ApplyModal(harmony, () => shown != null);
        }

        public static bool Open(Component over, Page page)
        {
            if (shown != null || over == null || page == null) return false;
            try
            {
                if (!Draw(over, page)) return false;
            }
            catch (Exception e)
            {
                Hooks.WarnOnce("detail page", e);
                Discard();
                return false;
            }
            owner = over;
            shown = page;
            openedFrame = Time.frameCount;
            keys.Spend();
            return true;
        }

        public static void Close()
        {
            if (shown == null) return;
            shown = null;
            owner = null;
            Discard();
            keys.Spend();
            MenuKeys.ModalClosed();
        }

        static void Discard()
        {
            if (layer != null) UnityEngine.Object.Destroy(layer);
            layer = null;
            window = null;
            font = null;
        }

        public static void Tick()
        {
            if (!applied) return;
            keys.Update();
            MenuKeys.UpdateModalRelease();
            if (shown == null) return;
            if (owner == null || !owner.gameObject.activeInHierarchy || layer == null) { Close(); return; }
            if (Time.frameCount == openedFrame) return;
            foreach (var key in new[] { MenuKey.Action, MenuKey.Cancel, MenuKey.Menu, MenuKey.Shortcut, MenuKey.Select })
                if (keys.Pressed(key)) { Close(); return; }
        }

        public static string Describe()
        {
            if (shown == null) return "detail page: closed";
            string Pairs(List<(string Name, string Value)> rows) => string.Join(", ", rows.Select(r => $"{r.Name} {r.Value}"));
            return $"detail page: open '{shown.Title}'; {Pairs(shown.Left)}; {Pairs(shown.Right)}; {Pairs(shown.Rows)}; notes {string.Join(", ", shown.Notes)}; " +
                $"{shown.FootTitle} {shown.Foot}; text '{shown.Text}'; room left {y - pad:0} of {window.rect.height:0}";
        }

        // --- drawing -------------------------------------------------------------------------------------------------------

        static bool Draw(Component over, Page page)
        {
            Discard();
            var canvas = over.GetComponentInParent<Canvas>()?.rootCanvas;
            if (canvas == null) return false;
            font = canvas.GetComponentsInChildren<UiText>(false)
                .FirstOrDefault(t => t != null && t.font != null && t.fontSize >= 24 && !string.IsNullOrWhiteSpace(t.text));
            if (font == null) return false;
            layer = new GameObject("Detail page") { layer = canvas.gameObject.layer };
            var root = Under(canvas.transform, layer);
            var own = layer.AddComponent<Canvas>();
            own.overrideSorting = true;
            own.sortingOrder = 30000;
            Part(root, "Shade", new Color(0f, 0f, 0f, 0.5f));
            window = Under(root, new GameObject("Window"));
            window.anchorMin = new Vector2(0.24f, 0.05f);
            window.anchorMax = new Vector2(0.76f, 0.95f);
            Frame(canvas.gameObject);

            float tall = root.rect.height > 0f ? root.rect.height : 1080f;
            size = tall * TextShare;
            pad = size * 1.2f;
            width = window.rect.width - 2f * pad;
            y = window.rect.height - pad * 0.8f;
            var title = Label("Title", page.Title, pad, width, 1.2f, Color.white, TextAnchor.MiddleCenter);
            y -= title;
            Rule();
            if (page.Left.Count + page.Right.Count > 0)
            {
                float top = y, half = width * 0.46f;
                foreach (var row in page.Left) Pair(row, pad, half);
                float low = y;
                y = top;
                foreach (var row in page.Right) Pair(row, pad + width - half, half);
                y = Math.Min(y, low);
                Rule();
            }
            foreach (var row in page.Rows) Described(row);
            foreach (var note in page.Notes) y -= Label("Note", note, pad, width, 1f, Color.white, TextAnchor.UpperLeft);
            if (page.Rows.Count + page.Notes.Count > 0 && page.Foot.Length + page.Text.Length > 0) Rule();
            if (page.Foot.Length > 0)
            {
                y -= Label("Foot title", page.FootTitle, pad, width, 1f, NameColor, TextAnchor.UpperLeft);
                y -= Label("Foot", page.Foot, pad, width, 1f, Color.white, TextAnchor.UpperLeft);
            }
            if (page.Text.Length > 0) y -= Label("Text", page.Text, pad, width, 1f, Color.white, TextAnchor.UpperLeft);
            return true;
        }

        // a name on the left of its column and its number on the right
        static void Pair((string Name, string Value) row, float left, float wide)
        {
            Label("Name", row.Name, left, wide, 1f, NameColor, TextAnchor.UpperLeft);
            y -= Label("Value", row.Value, left, wide, 1f, Color.white, TextAnchor.UpperRight);
        }

        // a name and, beside it, words that may go on over more lines
        static void Described((string Name, string Value) row)
        {
            float names = width * 0.36f;
            Label("Name", row.Name, pad, names, 1f, NameColor, TextAnchor.UpperLeft);
            y -= Label("Value", row.Value, pad + names, width - names, 1f, Color.white, TextAnchor.UpperLeft);
        }

        static void Rule()
        {
            var bar = Part(window, "Rule", new Color(1f, 1f, 1f, 0.35f)).rectTransform;
            bar.anchorMin = bar.anchorMax = bar.pivot = Vector2.zero;
            y -= size * 0.35f;
            bar.anchoredPosition = new Vector2(pad, y);
            bar.sizeDelta = new Vector2(width, 2f);
            y -= size * 0.35f;
        }

        // a text whose top is at y; returns its height
        static float Label(string name, string text, float left, float wide, float scale, Color color, TextAnchor anchor)
        {
            var go = new GameObject(name);
            var rect = Under(window, go);
            rect.anchorMin = rect.anchorMax = Vector2.zero;
            rect.pivot = new Vector2(0f, 1f);
            var label = go.AddComponent<UiText>();
            label.font = font.font;
            label.fontStyle = font.fontStyle;
            label.material = font.material;
            label.fontSize = Math.Max(12, Mathf.RoundToInt(size * scale));
            label.resizeTextForBestFit = false;
            label.supportRichText = false;
            label.raycastTarget = false;
            label.alignment = anchor;
            label.color = color;
            label.horizontalOverflow = HorizontalWrapMode.Wrap;
            label.verticalOverflow = VerticalWrapMode.Overflow;
            label.text = text;
            float line = size * scale * 1.36f;
            float tall = label.cachedTextGeneratorForLayout.GetPreferredHeight(text, label.GetGenerationSettings(new Vector2(wide, 0f))) / label.pixelsPerUnit;
            tall = Math.Max(line, tall);
            rect.anchoredPosition = new Vector2(left, y);
            rect.sizeDelta = new Vector2(wide, tall);
            return tall;
        }

        // the frame of the game's own windows, from one that is on screen
        static void Frame(GameObject source)
        {
            Image border = null, fill = null;
            foreach (var image in source.GetComponentsInChildren<Image>(true))
            {
                string name = image != null && image.sprite != null ? image.sprite.name : "";
                if (name == "UI_Common_WindowFrame01") border ??= image;
                if (name == "UI_Common_WindowFrame02" || name == "UI_Common_WindowFrame04") fill ??= image;
                if (border != null && fill != null) break;
            }
            var backing = Part(window, "Backing", new Color(0.03f, 0.04f, 0.10f));
            backing.rectTransform.offsetMin = new Vector2(4f, 4f);
            backing.rectTransform.offsetMax = new Vector2(-4f, -4f);
            if (fill != null) Skin(Part(window, "Fill", fill.color), fill);
            if (border != null) Skin(Part(window, "Frame", border.color), border);
        }

        static void Skin(Image image, Image from)
        {
            image.sprite = from.sprite;
            image.type = from.type;
            image.fillCenter = true;
        }

        static Image Part(RectTransform parent, string name, Color color)
        {
            var go = new GameObject(name);
            Under(parent, go);
            var image = go.AddComponent<Image>();
            image.color = color;
            image.raycastTarget = false;
            return image;
        }

        // a new object filling its parent
        static RectTransform Under(Transform parent, GameObject go)
        {
            go.layer = parent.gameObject.layer;
            var rect = go.AddComponent<RectTransform>();
            rect.SetParent(parent, false);
            rect.anchorMin = Vector2.zero;
            rect.anchorMax = Vector2.one;
            rect.offsetMin = rect.offsetMax = Vector2.zero;
            return rect;
        }
    }
}
