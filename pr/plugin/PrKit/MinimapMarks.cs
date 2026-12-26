using System;
using System.Collections.Generic;
using System.Linq;
using Last.Management;
using Last.Map;
using Last.UI;
using UnityEngine;
using UnityEngine.UI;

namespace PrKit
{
    // A mod's own marks on the world map: on the minimap in the corner (Last.UI.GpsOverlayController) and on the map menu
    // it opens (Last.UI.KeyInput.GpsMenuMapController). Both draw the world in one 800 x 800 picture, whatever size it is
    // shown at, and hang the towns' and the party's points on it at (x, -y), the positions of the game's gps_point table;
    // a mark is an Image placed the same way, above the towns' points and below the vehicles' and the party's.
    //     MinimapMarks.On = () => setting;                    // off by default: Tick() does nothing
    //     MinimapMarks.Source = mapId => marks;               // the marks of that world map now (null or empty: none)
    // and Tick() once a frame from the mod's runner. No hooks: the game's objects are read while they are shown, the marks
    // at most every Interval seconds, and Refresh() has the next Tick() read them at once (the setting changed). The
    // shape is a disc with a dark rim, so it reads over the see-through picture and over the high contrast one, which
    // changes nothing here (it swaps the picture and enlarges the party's point).
    public static class MinimapMarks
    {
        // A mark at a place (X, Y in the picture's units), or where a vehicle stands (its transportation id): that one
        // shows while the vehicle is parked on the map, not while the party rides it.
        public readonly struct Mark : IEquatable<Mark>
        {
            public readonly float X, Y;
            public readonly int Vehicle;
            public Mark(float x, float y) { X = x; Y = y; Vehicle = 0; }
            Mark(int vehicle) { X = Y = 0; Vehicle = vehicle; }
            public static Mark At(int vehicle) => new Mark(vehicle);
            public bool Equals(Mark o) => X == o.X && Y == o.Y && Vehicle == o.Vehicle;
            public override bool Equals(object o) => o is Mark m && Equals(m);
            public override int GetHashCode() => (X, Y, Vehicle).GetHashCode();
            public override string ToString() => Vehicle > 0 ? $"vehicle {Vehicle}" : $"{X:0.#},{Y:0.#}";
        }

        public static Func<bool> On = () => false;
        public static Func<int, IEnumerable<Mark>> Source;

        // a mark's width in the picture's units where the picture is shown at its full size (the map menu). On the smaller
        // minimap it shrinks with the square root only: at half size, the usual one, it is 0.7 times as wide on screen
        public static float Size = 32f;
        public static Color32 Fill = new Color32(255, 214, 0, 255), Rim = new Color32(16, 12, 0, 255);
        public static float Interval = 0.5f;

        const string HolderName = "prkit marks";

        // one of the two pictures: where its marks hang, and the Images made there (kept for the next marks)
        sealed class Layer
        {
            public string Name;
            public Transform Parent, Holder;
            public readonly List<Image> Images = new List<Image>();
            public List<Vector2> Shown = new List<Vector2>();
            public float Size;
        }
        static readonly Layer corner = new Layer { Name = "minimap" }, menu = new Layer { Name = "map menu" };
        static float next;
        static bool menuWas;

        // the marks showing now, on the minimap and on the map menu (tests)
        public static IReadOnlyList<Vector2> OnMinimap => corner.Shown;
        public static IReadOnlyList<Vector2> OnMenu => menu.Shown;

        public static void Refresh() => next = 0f;

        // once a frame
        public static void Tick()
        {
            try
            {
                if (!On())
                {
                    if (corner.Shown.Count > 0) Clear(corner);
                    if (menu.Shown.Count > 0) Clear(menu);
                    return;
                }
                var opened = OpenMenu();
                bool isOpen = opened != null;
                if (isOpen != menuWas) next = 0f;       // the map menu just opened: with its first picture
                menuWas = isOpen;
                if (Time.unscaledTime < next) return;
                next = Time.unscaledTime + Interval;
                var maps = MapUIManager.Instance;
                var gps = maps?.gpsOverlay;
                bool cornerShown = gps != null && gps.gameObject.activeInHierarchy;
                if (!cornerShown && !isOpen) return;
                var marks = Places(gps, Source?.Invoke(maps?.gpsCommonData?.MapId ?? 0));
                if (cornerShown && Draw(corner, gps.pointParent, marks)) Raise(corner.Holder, Movers(gps));
                if (isOpen && Draw(menu, opened.view.PointParent.transform, marks)) Lower(menu.Holder, Movers(opened));
            }
            catch (Exception e) { Hooks.WarnOnce("minimap-marks", e); next = Time.unscaledTime + 5f; }
        }

        // the map menu's map while the menu is open
        static Last.UI.KeyInput.GpsMenuMapController OpenMenu()
        {
            var m = GpsMenuUIManager.Instance;
            if (m == null || !m.IsOpen) return null;
            var map = m.controller?.mapController;
            var parent = map?.view?.PointParent;
            return parent != null && parent.activeInHierarchy ? map : null;
        }

        // the marks' positions in the picture, a vehicle's where it stands
        static List<Vector2> Places(GpsOverlayController gps, IEnumerable<Mark> marks)
        {
            var at = new List<Vector2>();
            if (marks == null) return at;
            foreach (var m in marks.Distinct())
            {
                if (m.Vehicle == 0) { at.Add(new Vector2(m.X, m.Y)); continue; }
                var list = gps?.transportationItemList;
                if (list == null || !list.ContainsKey(m.Vehicle)) continue;
                var p = list[m.Vehicle]?.Point;
                if (p != null && p.IsEnable && !p.IsIconOff) at.Add(p.Pos);   // IsIconOff: the party is aboard
            }
            return at;
        }

        // the points the marks stay below: the vehicles', then the party's
        static List<Transform> Movers(GpsOverlayController gps)
        {
            var above = new List<Transform>();
            var list = gps.transportationItemList;
            if (list != null)
                foreach (var kv in list)
                    if (kv.Value?.PointView != null) above.Add(kv.Value.PointView.transform);
            var pv = gps.playerPointItem?.PointView;
            if (pv != null) above.Add(pv.transform);
            return above;
        }

        static List<Transform> Movers(Last.UI.KeyInput.GpsMenuMapController map)
        {
            var above = new List<Transform>();
            var list = map.gpsPointContentList;
            for (int i = 0; list != null && i < list.Count; i++)
                if (list[i] != null && !list[i].IsPoint && list[i].gameObject.activeSelf) above.Add(list[i].transform);
            return above;
        }

        // The minimap makes its vehicles' points before the last towns': the marks go over every town's, and the vehicles'
        // and the party's over the marks (as the game itself does with the party's).
        static void Raise(Transform holder, List<Transform> above)
        {
            above.RemoveAll(t => t.parent != holder.parent);
            int at = holder.GetSiblingIndex();
            if (at == holder.parent.childCount - 1 - above.Count && above.All(t => t.GetSiblingIndex() > at)) return;
            holder.SetAsLastSibling();
            foreach (var t in above) t.SetAsLastSibling();
        }

        // The map menu fills the same points anew each time, the towns first: the marks go under the first of the others,
        // whose places among the points stay the game's.
        static void Lower(Transform holder, List<Transform> above)
        {
            int at = holder.GetSiblingIndex(), first = holder.parent.childCount;
            foreach (var t in above)
                if (t.parent == holder.parent) first = Math.Min(first, t.GetSiblingIndex());
            if (at > first) holder.SetSiblingIndex(first);
            else if (at < first - 1) holder.SetSiblingIndex(first - 1);
        }

        static bool Draw(Layer l, Transform parent, List<Vector2> at)
        {
            if (parent == null) return false;
            if (l.Holder == null || l.Parent != parent)
            {
                if (l.Holder != null) UnityEngine.Object.Destroy(l.Holder.gameObject);
                l.Images.Clear();
                var go = new GameObject(HolderName);
                go.layer = parent.gameObject.layer;
                l.Holder = go.AddComponent<RectTransform>();
                l.Holder.SetParent(parent, false);
                l.Holder.localPosition = Vector3.zero;
                l.Parent = parent;
            }
            var canvas = parent.GetComponentInParent<Canvas>()?.rootCanvas;
            float shown = canvas != null ? parent.lossyScale.x / canvas.transform.lossyScale.x : 1f;   // the picture's size on screen
            l.Size = Size / Mathf.Sqrt(shown > 0.01f ? shown : 1f);
            for (int i = 0; i < Math.Max(at.Count, l.Images.Count); i++)
            {
                if (i >= l.Images.Count) l.Images.Add(NewImage(l.Holder));
                var image = l.Images[i];
                bool used = i < at.Count;
                if (used)
                {
                    image.rectTransform.sizeDelta = new Vector2(l.Size, l.Size);
                    image.transform.localPosition = new Vector3(at[i].x, -at[i].y, 0f);
                }
                if (image.gameObject.activeSelf != used) image.gameObject.SetActive(used);
            }
            l.Shown = at;
            return true;
        }

        static void Clear(Layer l)
        {
            foreach (var i in l.Images)
                if (i != null) i.gameObject.SetActive(false);
            l.Shown = new List<Vector2>();
        }

        static Image NewImage(Transform holder)
        {
            var go = new GameObject("mark");
            go.layer = holder.gameObject.layer;
            go.AddComponent<RectTransform>().SetParent(holder, false);
            var image = go.AddComponent<Image>();
            image.sprite = Disc();
            image.raycastTarget = false;
            return image;
        }

        // the mark: a disc with a dark rim, smooth at any size (the picture has its smaller copies too)
        static Sprite disc;
        static Sprite Disc()
        {
            if (disc != null) return disc;
            const int n = 64;
            const float outer = 31f, inner = 21f;
            var px = new Color32[n * n];
            for (int y = 0; y < n; y++)
                for (int x = 0; x < n; x++)
                {
                    float d = Mathf.Sqrt((x - 31.5f) * (x - 31.5f) + (y - 31.5f) * (y - 31.5f));
                    var c = Color32.Lerp(Fill, Rim, Mathf.Clamp01(d - inner));
                    c.a = (byte)(255f * Mathf.Clamp01(outer - d));
                    px[y * n + x] = c;
                }
            var tex = new Texture2D(n, n, TextureFormat.RGBA32, true) { name = "prkit mark" };
            tex.SetPixels32(px);
            tex.filterMode = FilterMode.Trilinear;
            tex.wrapMode = TextureWrapMode.Clamp;
            tex.Apply(true, true);
            disc = Sprite.Create(tex, new Rect(0, 0, n, n), new Vector2(0.5f, 0.5f), 100f);
            disc.name = "prkit mark";
            UnityEngine.Object.DontDestroyOnLoad(tex);
            UnityEngine.Object.DontDestroyOnLoad(disc);
            return disc;
        }

        // what is drawn now (tests)
        public static string Describe() => string.Join("; ", new[] { corner, menu }.Select(l =>
            $"{l.Name}: {l.Shown.Count} mark(s)" +
            (l.Shown.Count == 0 ? "" : $" of {l.Size:0.#} units at " + string.Join(" ", l.Shown.Select(p => $"{p.x:0.#},{p.y:0.#}")))));
    }
}
