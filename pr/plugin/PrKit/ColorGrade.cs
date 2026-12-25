using System;
using System.IO;
using System.IO.Compression;

namespace PrKit
{
    // A picture's colors moved to another palette, as a table over the color cube: N x N x N colors, blended between
    // the 8 around a pixel's own. A mod that recolors one of the game's pictures ships this table instead of the
    // picture, and the game's own is repainted on the player's machine (BackdropLooks). tools/color_grade.py makes it.
    //   text: base64 of a zlib stream: one byte N, then N^3 RGB triples, red fastest, then green, then blue.
    // Black stays black (the game's pictures pad with it) and see-through stays as it is.
    // Two shorter texts: a PaletteSwap's ("swap:..."), a change known as a rule; "<text>><text>", one change after another.
    public sealed class ColorGrade
    {
        readonly int n;
        readonly byte[] table;

        readonly Func<byte, byte, byte, (byte R, byte G, byte B)> rule;     // the shorter texts' change, no table

        ColorGrade(int n, byte[] table) { this.n = n; this.table = table; }
        ColorGrade(Func<byte, byte, byte, (byte, byte, byte)> rule) { this.rule = rule; }

        public static ColorGrade Parse(string text)
        {
            int next = text.IndexOf('>');
            if (next >= 0)
            {
                ColorGrade first = Parse(text.Substring(0, next)), then = Parse(text.Substring(next + 1));
                return new ColorGrade((r, g, b) => { var c = first.Map(r, g, b); return then.Map(c.R, c.G, c.B); });
            }
            if (PaletteSwap.Is(text)) return new ColorGrade(PaletteSwap.Parse(text).Map);
            using var packed = new MemoryStream(Convert.FromBase64String(text));
            using var z = new ZLibStream(packed, CompressionMode.Decompress);
            using var all = new MemoryStream();
            z.CopyTo(all);
            var raw = all.ToArray();
            int n = raw.Length > 0 ? raw[0] : 0;
            if (n < 2 || raw.Length != 1 + 3 * n * n * n) throw new InvalidDataException($"color table of {raw.Length} bytes");
            var table = new byte[raw.Length - 1];
            Buffer.BlockCopy(raw, 1, table, 0, table.Length);
            return new ColorGrade(n, table);
        }

        public (byte R, byte G, byte B) Map(byte r, byte g, byte b)
        {
            if ((r | g | b) == 0) return (0, 0, 0);
            if (rule != null) return rule(r, g, b);
            // the cell of the cube and how far into it, in 255ths of a cell
            int R = r * (n - 1), G = g * (n - 1), B = b * (n - 1);
            int r0 = Math.Min(R / 255, n - 2), g0 = Math.Min(G / 255, n - 2), b0 = Math.Min(B / 255, n - 2);
            int fr = R - 255 * r0, fg = G - 255 * g0, fb = B - 255 * b0;
            long x = 0, y = 0, z = 0;
            for (int k = 0; k < 8; k++)
            {
                long w = (long)((k & 1) != 0 ? fr : 255 - fr) * ((k & 2) != 0 ? fg : 255 - fg) * ((k & 4) != 0 ? fb : 255 - fb);
                if (w == 0) continue;
                int i = 3 * (r0 + (k & 1) + n * (g0 + (k >> 1 & 1) + n * (b0 + (k >> 2))));
                x += w * table[i]; y += w * table[i + 1]; z += w * table[i + 2];
            }
            const long full = 255L * 255 * 255, half = full / 2;
            return ((byte)((x + half) / full), (byte)((y + half) / full), (byte)((z + half) / full));
        }

        // RGBA bytes repainted in place
        public void Apply(byte[] rgba)
        {
            int last = -1;
            (byte R, byte G, byte B) to = default;
            for (int i = 0; i + 3 < rgba.Length; i += 4)
            {
                if (rgba[i + 3] == 0) continue;
                int c = rgba[i] | rgba[i + 1] << 8 | rgba[i + 2] << 16;
                if (c != last) { to = Map(rgba[i], rgba[i + 1], rgba[i + 2]); last = c; }
                rgba[i] = to.R; rgba[i + 1] = to.G; rgba[i + 2] = to.B;
            }
        }
    }
}
