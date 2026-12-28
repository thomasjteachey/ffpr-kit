using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;

namespace PrKit
{
    // One picture of WorldPictures: how many cells it had and has, and for each cell it has the one it had (rows from the top).
    // No game types here, so it is checked offline (PrKit.Tests).
    public sealed class WorldPlan
    {
        public int OldWidth, OldHeight, Width, Height;
        public int[] Source;

        // {map id: its picture's plan} of a world_pictures.json
        public static Dictionary<int, WorldPlan> Read(string json)
        {
            using var doc = JsonDocument.Parse(json);
            var pictures = new Dictionary<string, WorldPlan>();
            foreach (var p in doc.RootElement.GetProperty("pictures").EnumerateObject())
            {
                int[] was = Numbers(p.Value.GetProperty("was")), now = Numbers(p.Value.GetProperty("is"));
                var plan = new WorldPlan { OldWidth = was[0], OldHeight = was[1], Width = now[0], Height = now[1], Source = new int[now[0] * now[1]] };
                for (int y = 0; y < plan.Height; y++)
                    for (int x = 0; x < plan.Width; x++)
                        plan.Source[y * plan.Width + x] = Math.Min(y, plan.OldHeight - 1) * plan.OldWidth + Math.Min(x, plan.OldWidth - 1);
                foreach (var run in p.Value.GetProperty("runs").EnumerateArray())
                {
                    var r = Numbers(run);
                    for (int k = 0; k < r[2]; k++) plan.Source[r[0] * plan.Width + r[1] + k] = r[3] * plan.OldWidth + r[4] + k * r[5];
                }
                if (plan.Source.Any(s => s < 0 || s >= plan.OldWidth * plan.OldHeight)) throw new InvalidDataException($"{p.Name}: a cell from outside the picture");
                pictures[p.Name] = plan;
            }
            var byMap = new Dictionary<int, WorldPlan>();
            foreach (var m in doc.RootElement.GetProperty("maps").EnumerateObject())
                if (pictures.TryGetValue(m.Value.GetString(), out var plan)) byMap[int.Parse(m.Name)] = plan;
            return byMap;
        }

        static int[] Numbers(JsonElement list) => list.EnumerateArray().Select(v => v.GetInt32()).ToArray();

        // For every pixel of a w x h picture (rows from the bottom, as Unity has them) the pixels it is drawn from, 1 or 9 each: a
        // cell that stays keeps its pixels, another scale takes the middle of nine points.
        public int[] Points(int w, int h)
        {
            bool scaled = Width != OldWidth || Height != OldHeight;
            int across = scaled ? 3 : 1, at = 0;
            var points = new int[w * h * across * across];
            for (int row = 0; row < h; row++)
                for (int x = 0; x < w; x++)
                {
                    int y = h - 1 - row;
                    for (int j = 0; j < across; j++)
                        for (int i = 0; i < across; i++)
                        {
                            double u = (x + (i + .5) / across) / w * Width, v = (y + (j + .5) / across) / h * Height;
                            int cx = (int)u, cy = (int)v, s = Source[cy * Width + cx];
                            int sx = (int)((s % OldWidth + u - cx) / OldWidth * w), sy = (int)((s / OldWidth + v - cy) / OldHeight * h);
                            if (!scaled && s == cy * Width + cx) { sx = x; sy = y; }
                            points[at++] = (h - 1 - Math.Min(sy, h - 1)) * w + Math.Min(sx, w - 1);
                        }
                }
            return points;
        }
    }
}
