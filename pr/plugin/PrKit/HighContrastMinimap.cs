using System;
using System.Collections.Generic;
using HarmonyLib;
using Last.UI;
using UnityEngine;
using UnityEngine.UI;

namespace PrKit
{
    // High contrast world minimap. The SNES randomizer hack's option (Osteoclave's changes) draws the world map's
    // minimap over the world instead of translucent, in a stronger palette, with a white location marker. In the
    // Pixel Remasters the world map's minimap (top right) is Last.UI.GpsOverlayController (the same class in all six
    // games): its map picture (gpsView.image, a sprite) and the party's point (playerPointItem.PointView, a
    // GpsOverlayPointView, a small red dot). While Current() is true the picture is opaque (its CanvasGroups too) with
    // its colours stretched (dark water darker, land brighter) and the party's point is drawn larger. Refresh() puts a
    // change of the setting on the minimap showing now, back to the game's picture when it is turned off.
    // Several plugins may each carry this class (each compiles its own kit): Decide() lets one plugin's setting have the
    // last word for all of them (a dedicated options mod's switch over a seed flag), and the copies and the game's saved
    // values are shared through the AppDomain, so any copy can draw the minimap or put it back.
    public static class HighContrastMinimap
    {
        // what the mod sets: whether the minimap is drawn high contrast
        public static Func<bool> Current = () => false;

        // a plugin whose setting decides for every plugin (each one's Current is then ignored); the last call wins
        const string DeciderKey = "prkit.minimap.hc.decider";
        public static void Decide(Func<bool> setting) => AppDomain.CurrentDomain.SetData(DeciderKey, setting);
        public static bool Decided => AppDomain.CurrentDomain.GetData(DeciderKey) is Func<bool>;
        public static float PointScale = 2.5f, Gain = 1.8f, Mid = 0.38f;

        // what happened (tests, logs)
        public static string Last = "";

        static bool applied, hooked;
        public static bool Hooked => hooked;
        static GpsOverlayController last;   // the minimap Initialize / Setup saw last

        public static bool Apply(Harmony h, string logTag = "[kit]")
        {
            if (applied) return hooked;
            applied = true;
            int n = 0;
            foreach (var name in new[] { "Initialize", "Setup" })
                if (Hooks.Patch(h, typeof(GpsOverlayController), name, typeof(HighContrastMinimap), postfix: nameof(Setup_Postfix))) n++;
            if (Hooks.Patch(h, typeof(GpsOverlayPointView), "SetImage", typeof(HighContrastMinimap), postfix: nameof(SetImage_Postfix))) n++;
            hooked = n == 3;
            Kit.Info($"{logTag} high contrast minimap: {n} of 3 hooks");
            return hooked;
        }

        static bool On()
        {
            try { return (AppDomain.CurrentDomain.GetData(DeciderKey) as Func<bool> ?? Current)?.Invoke() ?? false; }
            catch (Exception) { return false; }
        }

        public static void Setup_Postfix(GpsOverlayController __instance)
        {
            try { last = __instance; if (On()) Draw(__instance); }
            catch (Exception e) { Hooks.WarnOnce("minimap", e); }
        }

        // the party's point gets its picture again (each map): keep it large
        public static void SetImage_Postfix(GpsOverlayPointView __instance)
        {
            try
            {
                if (__instance == null || last == null || !On()) return;
                if (last.playerPointItem?.PointView?.Pointer == __instance.Pointer) Draw(last);
            }
            catch (Exception e) { Hooks.WarnOnce("minimap-point", e); }
        }

        // the setting changed: redraw the minimap showing now
        public static void Refresh()
        {
            try
            {
                if (last == null || last.Pointer == IntPtr.Zero) return;
                if (On()) Draw(last); else Restore(last);
            }
            catch (Exception e) { Hooks.WarnOnce("minimap-refresh", e); last = null; }
        }

        // the game's own values, kept to put back (shared: the copy that puts them back may not be the one that drew)
        static Dictionary<string, float> saved => Shared<Dictionary<string, float>>("prkit.minimap.hc.saved");
        static List<(CanvasGroup Group, float Alpha)> groupAlphas => Shared<List<(CanvasGroup, float)>>("prkit.minimap.hc.groups");

        public static void Draw(GpsOverlayController gps)
        {
            if (gps == null) return;
            var img = gps.gpsView?.image;
            if (img != null)
            {
                var c = img.color;
                if (c.a < 1f) saved["alpha"] = c.a;
                img.color = new Color(c.r, c.g, c.b, 1f);
                var hc = Contrast(img.sprite);
                if (hc != null && img.sprite != hc) img.sprite = hc;
            }
            int groups = 0;
            for (var t = gps.gpsView != null ? gps.gpsView.transform : gps.transform; t != null; t = t.parent)
            {
                var g = t.GetComponent<CanvasGroup>();
                if (g != null && g.alpha < 1f) { groupAlphas.Add((g, g.alpha)); g.alpha = 1f; groups++; }
                if (t.GetComponent<Canvas>() != null) break;
            }
            var pv = gps.playerPointItem?.PointView;
            if (pv != null)
            {
                var s = pv.transform.localScale;
                if (s.x != PointScale) { saved["px"] = s.x; saved["py"] = s.y; saved["pz"] = s.z; }
                pv.transform.localScale = new Vector3(PointScale, PointScale, 1f);
            }
            Last = $"high contrast: map image alpha 1, {groups} canvas group(s) raised, party point x{PointScale} ({(pv != null ? "set" : "none yet")})";
        }

        public static void Restore(GpsOverlayController gps)
        {
            if (gps == null) return;
            var img = gps.gpsView?.image;
            if (img != null)
            {
                if (img.sprite != null && originals.TryGetValue(img.sprite.name, out var src) && src != null) img.sprite = src;
                if (saved.TryGetValue("alpha", out var a0)) { var c = img.color; img.color = new Color(c.r, c.g, c.b, a0); }
            }
            foreach (var (g, a) in groupAlphas)
                try { if (g != null && g.Pointer != IntPtr.Zero && g.alpha >= 1f) g.alpha = a; } catch (Exception) { }
            groupAlphas.Clear();
            var pv = gps.playerPointItem?.PointView;
            if (pv != null && saved.TryGetValue("px", out var px))
                pv.transform.localScale = new Vector3(px, saved["py"], saved["pz"]);
            Last = "game's minimap";
        }

        // the minimap's picture with stronger contrast (dark water, bright land), made once per picture from the
        // game's own sprite (copied through a render texture: it isn't readable). Every plugin compiles its own copy
        // of this class, so the tables live in the AppDomain: two plugins with the minimap on share one copy instead
        // of each copying the other's copy again (gps_overlay_0_hc_hc_hc..., an 800x800 texture each time: lag).
        const string MadeKey = "prkit.minimap.hc.made", OriginalsKey = "prkit.minimap.hc.originals";
        const string Suffix = "_hc";
        static Dictionary<string, Sprite> made => Shared<Dictionary<string, Sprite>>(MadeKey);
        static Dictionary<string, Sprite> originals => Shared<Dictionary<string, Sprite>>(OriginalsKey);   // ours -> the game's

        static T Shared<T>(string key) where T : class, new()
        {
            if (AppDomain.CurrentDomain.GetData(key) is T d) return d;
            d = new T();
            AppDomain.CurrentDomain.SetData(key, d);
            return d;
        }

        static Sprite Contrast(Sprite src)
        {
            if (src == null || src.texture == null) return null;
            // already a high contrast copy: ours, or one from a plugin built on an older kit that keeps its own table
            if (originals.ContainsKey(src.name) || src.name.EndsWith(Suffix, StringComparison.Ordinal)) return src;
            string key = src.name + "/" + src.texture.GetInstanceID();
            if (made.TryGetValue(key, out var done) && done != null) return done;
            var t = src.texture;
            var rt = RenderTexture.GetTemporary(t.width, t.height, 0, RenderTextureFormat.ARGB32, RenderTextureReadWrite.sRGB);
            var was = RenderTexture.active;
            Graphics.Blit(t, rt);
            RenderTexture.active = rt;
            var tex = new Texture2D(t.width, t.height, TextureFormat.RGBA32, false);
            tex.ReadPixels(new Rect(0, 0, t.width, t.height), 0, 0);
            RenderTexture.active = was;
            RenderTexture.ReleaseTemporary(rt);
            var px = tex.GetPixels32();
            for (int i = 0; i < px.Length; i++)
            {
                var p = px[i];
                // the see-through is in the picture's own pixels (the image's alpha is already 1): solid
                px[i] = new Color32(Stretch(p.r), Stretch(p.g), Stretch(p.b), p.a > 0 ? (byte)255 : (byte)0);
            }
            tex.SetPixels32(px);
            tex.filterMode = t.filterMode;
            tex.wrapMode = TextureWrapMode.Clamp;
            tex.Apply(false, true);
            var hc = Sprite.Create(tex, src.rect, new Vector2(src.pivot.x / src.rect.width, src.pivot.y / src.rect.height), src.pixelsPerUnit);
            hc.name = src.name + Suffix;
            UnityEngine.Object.DontDestroyOnLoad(tex);
            UnityEngine.Object.DontDestroyOnLoad(hc);
            made[key] = hc;
            originals[hc.name] = src;
            Kit.Info($"[kit] minimap: high contrast copy of {src.name} ({t.width}x{t.height})");
            return hc;
        }

        static byte Stretch(byte v)
        {
            float f = (v / 255f - Mid) * Gain + Mid;
            return (byte)Mathf.Clamp(Mathf.RoundToInt(f * 255f), 0, 255);
        }

        // what the minimap is made of (tests)
        public static string Describe(GpsOverlayController gps)
        {
            var parts = new List<string>();
            var img = gps.gpsView?.image;
            parts.Add(img == null ? "no map image" : $"map image {img.color} sprite {img.sprite?.name}");
            for (var t = gps.gpsView != null ? gps.gpsView.transform : gps.transform; t != null; t = t.parent)
            {
                var g = t.GetComponent<CanvasGroup>();
                if (g != null) parts.Add($"group {t.name} alpha {g.alpha}");
                if (t.GetComponent<Canvas>() != null) break;
            }
            var pv = gps.playerPointItem?.PointView;
            if (pv != null) parts.Add($"party point scale {pv.transform.localScale}");
            return $"{gps.name} active {gps.gameObject.activeInHierarchy}: " + string.Join("; ", parts);
        }
    }
}
