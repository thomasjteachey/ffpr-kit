using System;
using System.Collections.Generic;
using System.Globalization;

namespace PrKit
{
    // Colors by how light they are: a row of colors from black to the lightest, evenly spaced. A picture or a glow in
    // other colors keeps its light and dark and takes these (EffectLooks: "ramp"). Black stays black.
    // tools/color_grade.py ramp() makes the row from an SNES palette, by the same measure.
    public sealed class ColorRamp
    {
        readonly (double R, double G, double B)[] row;

        ColorRamp((double, double, double)[] row) { this.row = row; }

        public static ColorRamp Parse(IReadOnlyList<string> colors)
        {
            if (colors == null || colors.Count < 2) throw new FormatException("a color ramp needs two colors or more");
            var row = new (double, double, double)[colors.Count];
            for (int i = 0; i < row.Length; i++)
            {
                var hex = colors[i].TrimStart('#');
                if (hex.Length != 6) throw new FormatException($"'{colors[i]}' isn't #RRGGBB");
                int rgb = int.Parse(hex, NumberStyles.HexNumber, CultureInfo.InvariantCulture);
                row[i] = ((rgb >> 16) / 255.0, (rgb >> 8 & 255) / 255.0, (rgb & 255) / 255.0);
            }
            return new ColorRamp(row);
        }

        // 0 to 1: between the eye's brightness and the strongest part, so a full blue counts as a middle tone, not a dark one
        public static double Light(double r, double g, double b) =>
            (Math.Max(r, Math.Max(g, b)) + 0.299 * r + 0.587 * g + 0.114 * b) / 2;

        public (double R, double G, double B) Map(double r, double g, double b)
        {
            double at = Math.Clamp(Light(r, g, b), 0, 1) * (row.Length - 1);
            int i = Math.Min((int)at, row.Length - 2);
            double f = at - i;
            var (x, y) = (row[i], row[i + 1]);
            return (x.R + (y.R - x.R) * f, x.G + (y.G - x.G) * f, x.B + (y.B - x.B) * f);
        }
    }
}
