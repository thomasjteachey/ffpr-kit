using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.RegularExpressions;
using UnityEngine;
using UnityEngine.UI;

namespace PrKit
{
    // The harness's `uitext`: what the player can read on screen, so a test checks a menu without a picture of it. Every
    // shown Text (its objects active, no canvas group faded out, inside the screen), one line of the screen a row.
    // Test runs only.
    static class HarnessUiText
    {
        const float SameRow = 0.012f;   // of the screen's height

        internal static string Read(string[] a)
        {
            Regex only = a.Length > 0 ? new Regex(string.Join(" ", a)) : null;
            var parts = new List<(float X, float Y, string Text)>();
            foreach (var t in UnityEngine.Object.FindObjectsOfType<Text>())
                if (t != null && t.enabled && !string.IsNullOrWhiteSpace(t.text) && t.color.a > 0.05f && Place(t.rectTransform, out var at))
                    parts.Add((at.x, at.y, Regex.Replace(t.text, "(<[^>]*>|\\s)+", " ").Trim()));
            var cursors = new List<(float X, float Y, string Text)>();
            foreach (var c in UnityEngine.Object.FindObjectsOfType<Last.UI.Cursor>())
                if (c != null && c.image != null && c.image.enabled && Place(c.image.rectTransform, out var at)) cursors.Add((at.x, at.y, ">"));
            // a cursor's picture hangs below the line it points at: it goes with the nearest text from its middle up
            foreach (var c in cursors)
            {
                var above = parts.Where(p => p.Text != ">" && p.Y >= c.Y - SameRow).OrderBy(p => p.Y).Take(1).ToList();
                parts.Add((c.X, above.Count > 0 ? above[0].Y : c.Y, ">"));
            }
            var rows = new List<string>();
            foreach (var p in parts.OrderByDescending(p => p.Y))
            {
                if (rows.Count == 0 || row - p.Y > SameRow) { Flush(rows); row = p.Y; rows.Add(null); }
                line.Add((p.X, p.Text));
            }
            Flush(rows);
            var shown = rows.Where(r => !string.IsNullOrEmpty(r) && (only == null || only.IsMatch(r))).ToList();
            return $"uitext: {shown.Count} rows\n" + string.Join("\n", shown.Select(r => "  " + r));
        }

        static float row;
        static readonly List<(float X, string Text)> line = new List<(float X, string Text)>();

        static void Flush(List<string> rows)
        {
            if (rows.Count > 0) rows[rows.Count - 1] = string.Join(" | ", line.OrderBy(p => p.X).Select(p => p.Text));
            line.Clear();
        }

        // `uirect REGEX`: the UI objects whose path (or text) matches, shown or hidden: which of them is switched off, where
        // each lies (of a 1920x1080 screen, from the top left) and its text, for a text a mod adds that doesn't show or
        // doesn't fit. One line each, 60 at most.
        internal static string Rects(string[] a)
        {
            if (a.Length == 0) return "error: uirect REGEX";
            var only = new Regex(string.Join(" ", a));
            var rows = new List<string>();
            var corners = new Il2CppInterop.Runtime.InteropTypes.Arrays.Il2CppStructArray<Vector3>(4);
            foreach (var rect in Resources.FindObjectsOfTypeAll<RectTransform>())
            {
                if (rect == null || !rect.gameObject.scene.IsValid()) continue;
                Canvas canvas = null;       // (GetComponentInParent passes over what is switched off)
                for (Transform t = rect; t != null && canvas == null; t = t.parent) canvas = t.GetComponent<Canvas>();
                if (canvas == null || !canvas.gameObject.activeInHierarchy) continue;
                var text = rect.GetComponent<Text>();
                string path = "", off = "";
                for (Transform t = rect; t != null && t != canvas.transform; t = t.parent)
                {
                    path = "/" + t.name + path;
                    if (!t.gameObject.activeSelf) off = t.name;
                }
                if (!only.IsMatch(path + (text == null ? "" : " '" + text.text + "'"))) continue;
                var root = canvas.rootCanvas;
                var camera = root.renderMode == RenderMode.ScreenSpaceOverlay ? null : root.worldCamera;
                rect.GetWorldCorners(corners);
                var low = RectTransformUtility.WorldToScreenPoint(camera, corners[0]);
                var high = RectTransformUtility.WorldToScreenPoint(camera, corners[2]);
                float kx = 1920f / Math.Max(1, Screen.width), ky = 1080f / Math.Max(1, Screen.height);
                rows.Add($"{path}: x {low.x * kx:0}..{high.x * kx:0} y {1080 - high.y * ky:0}..{1080 - low.y * ky:0}" +
                         (off.Length > 0 ? $", off ({off})" : ", on") +
                         (text == null ? "" : $", font {text.fontSize}{(text.resizeTextForBestFit ? " fit" : "")}, '{Regex.Replace(text.text ?? "", "\\s+", " ")}'"));
            }
            return $"uirect: {rows.Count} objects\n" + string.Join("\n", rows.OrderBy(r => r, StringComparer.Ordinal).Take(60).Select(r => "  " + r));
        }

        // where its middle is, in the screen's 0..1; false: not to be seen
        static bool Place(RectTransform rect, out Vector2 at)
        {
            at = default;
            var canvas = rect.GetComponentInParent<Canvas>();
            if (canvas == null || !canvas.enabled) return false;
            for (Transform t = rect; t != null; t = t.parent)
            {
                var group = t.GetComponent<CanvasGroup>();
                if (group == null) continue;
                if (group.alpha < 0.05f) return false;
                if (group.ignoreParentGroups) break;
            }
            canvas = canvas.rootCanvas;
            var middle = rect.TransformPoint(rect.rect.center);
            var camera = canvas.renderMode == RenderMode.ScreenSpaceOverlay ? null : canvas.worldCamera;
            var px = RectTransformUtility.WorldToScreenPoint(camera, middle);
            at = new Vector2(px.x / Math.Max(1, Screen.width), px.y / Math.Max(1, Screen.height));
            return at.x >= 0 && at.x <= 1 && at.y >= 0 && at.y <= 1;
        }
    }
}
