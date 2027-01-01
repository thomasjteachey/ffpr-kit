using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.RegularExpressions;
using UnityEngine;
using Object = UnityEngine.Object;

namespace PrKit
{
    // The harness command `film`: something quick (a casting motion, a battle entry) as a strip of pictures on one sheet.
    // A `shot` is asked for from outside and comes many frames after the thing it should show; a film takes its pictures
    // in the game's own frames, from the battle log line that starts it. With `turbo on` a frame is always 1/60 s of game
    // time, however long a picture takes, so two runs' films show the same moments.
    //   film 40 3 C:\shots\cast.png 240 when uses ability \[31\]
    //   film 90 4 C:\shots\room.png 160 when warp: SNES map 122      (a line of a ported event's log)
    // `each` instead of `when`: one picture `every` frames after each line that matches (a battle's forms); `film end`
    // writes the sheet with what it has.
    //   film 12 40 C:\shots\forms.png 480 each fight \d+ form
    public static partial class Harness
    {
        const int FilmAcross = 10;
        static readonly List<RenderTexture> filmed = new List<RenderTexture>();
        static int filmLeft, filmEvery, filmNext, filmWidth;
        static string filmPath, filmState = "no film";
        static Regex filmCue;
        static bool filmEach;

        static string Film(string[] a)
        {
            if (a.Length == 0) return filmState;
            if (a.Length == 1 && a[0] == "end")
            {
                if (filmLeft == 0) return filmState;
                if (filmed.Count > 0) FilmSheet();
                else { FilmEnd(); filmState = "no picture filmed"; }
                return filmState;
            }
            int cue = Array.FindIndex(a, x => x == "when" || x == "each");
            var head = cue < 0 ? a : a.Take(cue).ToArray();
            if (head.Length < 3 || !int.TryParse(head[0], out int count) || !int.TryParse(head[1], out int every) || cue == a.Length - 1)
                return "error: film <count> <every> <sheet.png> [width] [when|each <regex>] | film end";
            filmWidth = 320;
            if (head.Length > 3 && !int.TryParse(head[3], out filmWidth)) return "error: film: the width is a number";
            FilmEnd();
            filmLeft = Math.Clamp(count, 1, 240);
            filmEvery = Math.Max(1, every);
            filmPath = head[2];
            filmCue = cue < 0 ? null : new Regex(string.Join(" ", a.Skip(cue + 1)));
            filmEach = cue >= 0 && a[cue] == "each";
            filmNext = filmEach ? int.MaxValue : Time.frameCount;
            return filmState = $"filming {filmLeft} pictures" + (filmCue == null ? "" : $" from \"{filmCue}\"");
        }

        internal static void FilmCue(string line)
        {
            if (filmLeft == 0 || filmCue == null || !filmCue.IsMatch(line)) return;
            if (filmEach) { filmNext = Time.frameCount + filmEvery; return; }
            filmCue = null;
            filmNext = Time.frameCount;
        }

        static void FilmTick()
        {
            if (filmLeft == 0 || filmCue != null && !filmEach || Time.frameCount < filmNext) return;
            filmNext = filmEach ? int.MaxValue : Time.frameCount + filmEvery;
            try
            {
                var p = Compose();
                FilmFrame(p.Rt);
                Free(ref p.Rt);
            }
            catch (Exception e) { FilmEnd(); filmState = $"error: film: {e.GetType().Name}: {e.Message}"; return; }
            if (--filmLeft == 0) FilmSheet();
        }

        // the pictures so far on one sheet
        static void FilmSheet()
        {
            try
            {
                int w = filmed[0].width, h = filmed[0].height, n = filmed.Count, across = Math.Min(FilmAcross, n), down = (n + across - 1) / across;
                var sheet = new Texture2D(across * w, down * h, TextureFormat.RGB24, false);
                var was = RenderTexture.active;
                for (int i = 0; i < n; i++)
                {
                    RenderTexture.active = filmed[i];
                    sheet.ReadPixels(new Rect(0, 0, w, h), i % across * w, (down - 1 - i / across) * h);
                }
                RenderTexture.active = was;
                sheet.Apply();
                byte[] png = ImageConversion.EncodeToPNG(sheet);
                Object.Destroy(sheet);
                File.WriteAllBytes(filmPath, png);
                filmState = $"filmed {n} pictures, one each {filmEvery} frames, {across} across, {w}x{h} each: {filmPath}";
            }
            catch (Exception e) { filmState = $"error: film: {e.GetType().Name}: {e.Message}"; }
            FilmEnd();
        }

        static void FilmFrame(RenderTexture picture)
        {
            // (a battle's end unloads what no scene uses, and the pictures wait past it)
            int w = Math.Max(16, filmWidth);
            var copy = new RenderTexture(w, Math.Max(16, (int)Math.Round((double)w * picture.height / picture.width)), 0) { hideFlags = HideFlags.HideAndDontSave };
            Graphics.Blit(picture, copy);
            filmed.Add(copy);
        }

        static void FilmEnd()
        {
            foreach (var t in filmed) { var gone = t; Free(ref gone); }
            filmed.Clear();
            filmLeft = 0;
            filmCue = null;
            filmEach = false;
        }
    }
}
