using System;
using System.Collections.Generic;
using System.Globalization;
using System.Text.Json;

namespace PrKit
{
    // The pictures a mod's weapons are in battle, as data: the game's sprite in the mod's colors, with the pixels the mod
    // drew itself. No game type here: WeaponLooks draws them.
    //
    //   { "weapons": { "<weapon id>": { "asset": "wp_ff6_sw01_c00",       the game's group it is made of
    //                                   "sprite": "Default_01",           (the group's sprite shown for Default_00)
    //                                   "colors": { "F6FFFF": "FF8000" }, (the sprite's colors -> the mod's)
    //                                   "grade": "swap:...",              (a ColorGrade for the colors not named)
    //                                   "drawing": "1E", "palette": ["000000", ...8] } },
    //     "drawings": { "1E": { "Default_00": { "x": 0, "y": 0, "rows": ["..12", "0..3"] } } },
    //     "effects": { "<battle_effect_asset id>": an EffectLook }, "trails": { "<weapon id>": <the game's weapon id> } }
    // A drawing's rows go down from the top, x and y are its lower left corner in the sprite; '.' keeps the sprite's
    // pixel, 0 clears it, 1-7 is a palette color.
    public sealed class WeaponPictures
    {
        public sealed class Look
        {
            public string Asset, Sprite, Drawing;
            public ColorGrade Grade;
            public readonly Dictionary<int, int> Colors = new Dictionary<int, int>();   // rgb -> rgb
            public int[] Palette = Array.Empty<int>();
        }

        public sealed class Drawn { public int X, Y; public string[] Rows; }

        public sealed class Picture { public byte[] Rgba; public int Width, Height, Left, Bottom; }   // rows from the bottom; the room added there

        public readonly Dictionary<int, Look> Looks = new Dictionary<int, Look>();
        public readonly Dictionary<string, Dictionary<string, Drawn>> Drawings = new Dictionary<string, Dictionary<string, Drawn>>();
        public readonly Dictionary<int, string> Effects = new Dictionary<int, string>();   // each an EffectLook's JSON
        public readonly Dictionary<int, int> Trails = new Dictionary<int, int>();

        const int Near = 3;                                           // a channel the graphics card may be off by

        static int Rgb(string hex) => int.Parse(hex, NumberStyles.HexNumber, CultureInfo.InvariantCulture);

        public static WeaponPictures Parse(string json)
        {
            var all = new WeaponPictures();
            using var doc = JsonDocument.Parse(json);
            var root = doc.RootElement;
            foreach (var w in root.GetProperty("weapons").EnumerateObject())
            {
                var look = new Look { Asset = w.Value.GetProperty("asset").GetString() };
                if (w.Value.TryGetProperty("sprite", out var sprite)) look.Sprite = sprite.GetString();
                if (w.Value.TryGetProperty("colors", out var colors))
                    foreach (var c in colors.EnumerateObject()) look.Colors[Rgb(c.Name)] = Rgb(c.Value.GetString());
                if (w.Value.TryGetProperty("grade", out var grade)) look.Grade = ColorGrade.Parse(grade.GetString());
                if (w.Value.TryGetProperty("drawing", out var drawing))
                {
                    look.Drawing = drawing.GetString();
                    var palette = new List<int>();
                    foreach (var c in w.Value.GetProperty("palette").EnumerateArray()) palette.Add(Rgb(c.GetString()));
                    look.Palette = palette.ToArray();
                }
                all.Looks[int.Parse(w.Name, CultureInfo.InvariantCulture)] = look;
            }
            foreach (var d in root.GetProperty("drawings").EnumerateObject())
            {
                var sprites = all.Drawings[d.Name] = new Dictionary<string, Drawn>();
                foreach (var s in d.Value.EnumerateObject())
                {
                    var rows = new List<string>();
                    foreach (var r in s.Value.GetProperty("rows").EnumerateArray()) rows.Add(r.GetString());
                    sprites[s.Name] = new Drawn { X = s.Value.GetProperty("x").GetInt32(), Y = s.Value.GetProperty("y").GetInt32(), Rows = rows.ToArray() };
                }
            }
            if (root.TryGetProperty("effects", out var effects))
                foreach (var e in effects.EnumerateObject())
                    all.Effects[int.Parse(e.Name, CultureInfo.InvariantCulture)] = e.Value.GetRawText();
            if (root.TryGetProperty("trails", out var trails))
                foreach (var t in trails.EnumerateObject())
                    all.Trails[int.Parse(t.Name, CultureInfo.InvariantCulture)] = t.Value.GetInt32();
            return all;
        }

        // Whether the look changes this sprite at all.
        public bool Changes(Look look, string sprite) =>
            look.Colors.Count > 0 || look.Grade != null || look.Drawing != null && Drawings.TryGetValue(look.Drawing, out var d) && d.ContainsKey(sprite);

        // The game's sprite (RGBA, rows from the bottom) as the look has it. The picture grows where a drawing leaves the
        // sprite's: Left and Bottom are the pixels added on those sides, for the pivot.
        public Picture Make(Look look, string sprite, byte[] rgba, int width, int height)
        {
            Drawn drawn = null;
            if (look.Drawing != null && Drawings.TryGetValue(look.Drawing, out var sprites)) sprites.TryGetValue(sprite, out drawn);
            int left = 0, bottom = 0, right = width, top = height;
            if (drawn != null)
            {
                left = Math.Min(left, drawn.X);
                bottom = Math.Min(bottom, drawn.Y);
                top = Math.Max(top, drawn.Y + drawn.Rows.Length);
                foreach (var row in drawn.Rows) right = Math.Max(right, drawn.X + row.Length);
            }
            var to = new Picture { Width = right - left, Height = top - bottom, Left = -left, Bottom = -bottom };
            to.Rgba = new byte[4 * to.Width * to.Height];
            var known = new Dictionary<int, int>();
            for (int y = 0; y < height; y++)
                for (int x = 0; x < width; x++)
                {
                    int from = 4 * (y * width + x);
                    if (rgba[from + 3] == 0) continue;
                    int color = rgba[from] << 16 | rgba[from + 1] << 8 | rgba[from + 2];
                    if (!known.TryGetValue(color, out var mine)) known[color] = mine = Color(look, color);
                    Set(to, x - left, y - bottom, mine, rgba[from + 3]);
                }
            if (drawn == null) return to;
            for (int r = 0; r < drawn.Rows.Length; r++)
                for (int c = 0; c < drawn.Rows[r].Length; c++)
                {
                    char p = drawn.Rows[r][c];
                    if (p == '.') continue;
                    int index = p - '0';
                    Set(to, drawn.X + c - left, drawn.Y + drawn.Rows.Length - 1 - r - bottom,
                        index == 0 ? 0 : look.Palette[index], (byte)(index == 0 ? 0 : 255));
                }
            return to;
        }

        // Pictures (rows from the bottom) in square cells next to each other, each in the middle of its cell.
        public static byte[] SideBySide(IReadOnlyList<(byte[] Rgba, int W, int H)> pictures, int side)
        {
            var to = new byte[4 * side * side * pictures.Count];
            for (int k = 0; k < pictures.Count; k++)
            {
                var (rgba, w, h) = pictures[k];
                int left = k * side + (side - w) / 2, bottom = (side - h) / 2;
                for (int y = 0; y < h; y++)
                    Array.Copy(rgba, 4 * y * w, to, 4 * ((bottom + y) * side * pictures.Count + left), 4 * w);
            }
            return to;
        }

        static void Set(Picture p, int x, int y, int rgb, byte alpha)
        {
            int at = 4 * (y * p.Width + x);
            p.Rgba[at] = (byte)(rgb >> 16); p.Rgba[at + 1] = (byte)(rgb >> 8); p.Rgba[at + 2] = (byte)rgb; p.Rgba[at + 3] = alpha;
        }

        static int Color(Look look, int rgb)
        {
            if (look.Colors.TryGetValue(rgb, out var exact)) return exact;
            foreach (var c in look.Colors)
                if (Math.Abs((c.Key >> 16) - (rgb >> 16)) <= Near && Math.Abs((c.Key >> 8 & 255) - (rgb >> 8 & 255)) <= Near
                    && Math.Abs((c.Key & 255) - (rgb & 255)) <= Near) return c.Value;
            if (look.Grade == null) return rgb;                       // a color the mod left alone
            var to = look.Grade.Map((byte)(rgb >> 16), (byte)(rgb >> 8), (byte)rgb);
            return to.R << 16 | to.G << 8 | to.B;
        }
    }
}
