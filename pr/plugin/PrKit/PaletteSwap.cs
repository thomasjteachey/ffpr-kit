using System;
using System.Globalization;

namespace PrKit
{
    // Colors changed as a randomizer changes a palette: a color's place among the others picks a rule, and the rule trades
    // the color's red, green and blue and moves the middle one of the three. The places are the randomizer's own, worked
    // out on the console's 5 bit colors, so a palette color lands where its ROM has it; the many colors a remaster paints
    // between them follow the same rules. A form of ColorGrade's text; tools/palette_swap.py writes it.
    //   text: swap:<places>:<rule>,<rule>...
    //   places: a digit each, which rule holds: 1 digit, one rule for every color; 94, by brightness (red + green + blue,
    //           0 to 93); 64, by hue (Hue)
    //   rule: <trade 0-7><+ or -><degree>: the trade's bits swap green and blue (4), then red and blue (2), then red and
    //         green (1); the degree moves the middle part that many 90ths of the way to the highest (+) or lowest (-)
    public sealed class PaletteSwap
    {
        const string Mark = "swap:";
        const double Near = 1.2;                    // two parts of a color this close count as alike

        readonly int[] places;
        readonly (int Trade, int Degree)[] rules;

        PaletteSwap(int[] places, (int, int)[] rules) { this.places = places; this.rules = rules; }

        public static bool Is(string text) => text.StartsWith(Mark, StringComparison.Ordinal);

        public static PaletteSwap Parse(string text)
        {
            var parts = text.Split(':');
            if (!Is(text) || parts.Length != 3) throw new FormatException($"'{text}' isn't a palette swap");
            var rules = Array.ConvertAll(parts[2].Split(','), r =>
                (r[0] - '0', int.Parse(r.AsSpan(1), NumberStyles.AllowLeadingSign, CultureInfo.InvariantCulture)));
            var places = Array.ConvertAll(parts[1].ToCharArray(), c => c - '0');
            if (places.Length is not (1 or 64 or 94)) throw new FormatException($"{places.Length} places in a palette swap");
            foreach (var (trade, _) in rules) if (trade is < 0 or > 7) throw new FormatException($"trade {trade}");
            foreach (int p in places) if (p < 0 || p >= rules.Length) throw new FormatException($"rule {p} of {rules.Length}");
            return new PaletteSwap(places, rules);
        }

        public (byte R, byte G, byte B) Map(byte r, byte g, byte b)
        {
            var (trade, degree) = rules[places[Place(Five(r), Five(g), Five(b))]];
            int x = r, y = g, z = b;
            if ((trade & 4) != 0) (y, z) = (z, y);
            if ((trade & 2) != 0) (x, z) = (z, x);
            if ((trade & 1) != 0) (x, y) = (y, x);
            int low = Math.Min(x, Math.Min(y, z)), high = Math.Max(x, Math.Max(y, z)), middle = x + y + z - low - high;
            double far = Math.Abs(degree) / 90.0;
            byte moved = (byte)Math.Round((1 - far) * middle + far * (degree < 0 ? low : high));
            // the first of the parts that are the middle one
            if (x == middle) return (moved, (byte)y, (byte)z);
            return y == middle ? ((byte)x, moved, (byte)z) : ((byte)x, (byte)y, moved);
        }

        int Place(int r, int g, int b) => places.Length switch { 1 => 0, 94 => r + g + b, _ => Hue(r, g, b) };

        static int Five(byte c) => (c * 31 + 127) / 255;

        // Which parts are clearly apart (bits 2-0: red and green, red and blue, green and blue), and which is the higher of
        // two that aren't (bits 5-3).
        static int Hue(int r, int g, int b)
        {
            bool rg = Apart(r, g), rb = Apart(r, b), gb = Apart(g, b);
            return (rg ? 4 : 0) | (rb ? 2 : 0) | (gb ? 1 : 0) | (r >= g && !rg ? 32 : 0) | (r >= b && !rb ? 16 : 0) | (g >= b && !gb ? 8 : 0);
        }

        static bool Apart(int a, int b) =>
            a > 0 && b > 0 ? Math.Max(a, b) / (double)Math.Min(a, b) >= Near : Math.Abs(a - b) > 1;
    }
}
