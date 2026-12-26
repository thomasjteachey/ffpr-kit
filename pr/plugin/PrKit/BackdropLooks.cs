using System;
using System.Collections.Generic;
using System.IO;
using System.Text.Json;
using HarmonyLib;
using Last.Battle;
using Last.Data.Master;
using UnityEngine;

namespace PrKit
{
    // Battle backgrounds that are one of the game's in other colors: the mod's battle_background_asset row names the
    // game's asset, and the picture is repainted by the row's ColorGrade when a battle shows it. So the mod ships no
    // picture, several rows can use one painting, and the game's own rows keep the game's colors.
    //
    //   BackdropLooks.Install(harmony, file);        once, in the plugin's Load
    //   file: {"backgrounds": {"<battle_background_asset id>": {"asset": "bg_ff6_01", "grade": "<ColorGrade>"}}}
    //
    // The row is the one the game loads (InstantiateManager.LoadBackground: the battle's own, and a background put in
    // mid-battle). The repaint is BattleBackdropTextures', put back for the next row.
    // An add-on that draws a picture of its own in the background's place (an SNES picture of the same scene) passes its
    // pixels through Repainted, so the mod's colors hold there too, whichever plugin's kit copy has the looks.
    public static class BackdropLooks
    {
        sealed class Look { public string Asset; public string Text; public ColorGrade Grade; }

        static readonly Dictionary<int, Look> looks = new Dictionary<int, Look>();
        static bool installed;
        static int row;
        public static string Status = "none";
        public static int Shown;                    // battles' backgrounds shown repainted

        const string SharedKey = "prkit.backdrop.repaint";   // Action<byte[]> (RGBA), null: the game's colors

        static Action<byte[]> Shared => AppDomain.CurrentDomain.GetData(SharedKey) as Action<byte[]>;

        // A picture an add-on draws for the loaded background, in the colors its row has: a copy, or `px` itself where
        // the game's colors hold.
        public static Color32[] Repainted(Color32[] px)
        {
            var paint = Shared;
            if (paint == null || px == null) return px;
            var raw = new byte[4 * px.Length];
            for (int i = 0; i < px.Length; i++)
            {
                raw[4 * i] = px[i].r; raw[4 * i + 1] = px[i].g; raw[4 * i + 2] = px[i].b; raw[4 * i + 3] = px[i].a;
            }
            paint(raw);
            var to = new Color32[px.Length];
            for (int i = 0; i < to.Length; i++) to[i] = new Color32(raw[4 * i], raw[4 * i + 1], raw[4 * i + 2], raw[4 * i + 3]);
            return to;
        }

        public static string Install(Harmony h, string file)
        {
            looks.Clear();
            if (file == null || !File.Exists(file)) return Status = "none";
            try
            {
                using var doc = JsonDocument.Parse(File.ReadAllText(file));
                foreach (var p in doc.RootElement.GetProperty("backgrounds").EnumerateObject())
                    looks[int.Parse(p.Name)] = new Look
                    { Asset = p.Value.GetProperty("asset").GetString(), Text = p.Value.GetProperty("grade").GetString() };
            }
            catch (Exception e)
            {
                looks.Clear();
                Kit.Warn($"[backdrop looks] {Path.GetFileName(file)}: {e.Message}");
                return Status = "bad file";
            }
            if (!installed && looks.Count > 0)
                installed = Hooks.Patch(h, typeof(InstantiateManager), nameof(InstantiateManager.LoadBackground),
                    typeof(BackdropLooks), prefix: nameof(Loading)) && BattleBackdropTextures.Install(h);
            return Status = $"{looks.Count} backgrounds in the mod's colors{(installed ? "" : " (not hooked)")}";
        }

        static void Loading(int __0)
        {
            try { Choose(__0); }
            catch (Exception e) { Hooks.WarnOnce("backdroplooks.load", e); }
        }

        static void Choose(int id)
        {
            row = id;
            ColorGrade grade = null;
            string name = null;
            if (looks.TryGetValue(id, out var look))
            {
                name = Master.Get<BattleBackgroundAsset>(id)?.AssetName;
                if (string.Equals(name, look.Asset, StringComparison.OrdinalIgnoreCase)) { grade = look.Grade ??= ColorGrade.Parse(look.Text); Shown++; }
                else Kit.Warn($"[backdrop looks] background {id} is {name ?? "no row"}, not {look.Asset}: the game's colors");
            }
            // each copy clears only a repaint of its own
            if (grade != null) AppDomain.CurrentDomain.SetData(SharedKey, (Action<byte[]>)grade.Apply);
            else if (Shared?.Target is ColorGrade) AppDomain.CurrentDomain.SetData(SharedKey, null);
            BattleBackdropTextures.Paint(grade == null ? null : id.ToString(), grade);
            Status = grade == null ? $"background {id}: the game's colors" : $"background {id}: {name} in the mod's colors";
        }

        public static string Describe() => $"backdrop looks: {looks.Count} rows, last loaded {row}; {Status}; {Shown} shown";
    }
}
