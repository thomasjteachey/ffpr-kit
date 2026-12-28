#if FF4_BUILD || FF5_BUILD || FF6_BUILD
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
using Last.Battle;
using Last.Defaine;
using UnityEngine;

namespace PrKit
{
    // A fighter's colors by the conditions on him, as a mod draws them: the outline glows and fades again in a color of its
    // condition (several together), and a condition can color the face. The game's fighters have a shader that swaps six
    // colors (its Berserk paints the skin with it): the outline takes the sixth, a face the first ones.
    //
    //   {"frames": 256, "glows": [{"condition": <ConditionType>, "rgb": [1, 0, 0]}],
    //    "faces": [{"condition": <ConditionType>, "after": [[r, g, b]..]}],
    //    "painted": [<conditions the game paints itself>],
    //    "fighters": {"<character id>_<job>": {"outline": [r, g, b], "skin": [[r, g, b]..], "slots": <how many the game paints>}}}
    //
    //   FighterGlow.Load(file);    in the plugin's Load
    //   FighterGlow.Tick();        every frame
    // Harness: `fighterglow`.
    public static class FighterGlow
    {
        const int Slots = 6, Outline = 6;
        const float FramesASecond = 60f;
        const string Keyword = "ENABLE_OVERRIDE_SKIN_COLOR", Enable = "_EnableOverrideSkin";
        static readonly Color Unused = new Color(1f, 0f, 1f, 1f);        // no sprite has it

        sealed class Fighter { public Color Edge; public Color[] Skin; public int Painted; }

        static readonly List<(int Condition, Vector3 Color)> glows = new();
        static readonly List<(int Condition, Color[] After)> faces = new();
        static readonly HashSet<int> painted = new();
        static readonly Dictionary<string, Fighter> fighters = new();
        static readonly Dictionary<IntPtr, bool> colored = new();        // a material this has colored; whether its face too
        static float period;
        static string last = "nothing yet";

        public static bool Load(string file)
        {
            if (!File.Exists(file)) return false;
            try
            {
                using var doc = JsonDocument.Parse(File.ReadAllText(file));
                var root = doc.RootElement;
                period = root.GetProperty("frames").GetInt32() / FramesASecond;
                foreach (var g in root.GetProperty("glows").EnumerateArray())
                {
                    var c = g.GetProperty("rgb");
                    glows.Add((g.GetProperty("condition").GetInt32(), new Vector3(c[0].GetSingle(), c[1].GetSingle(), c[2].GetSingle())));
                }
                foreach (var f in root.GetProperty("faces").EnumerateArray())
                    faces.Add((f.GetProperty("condition").GetInt32(), Colors(f.GetProperty("after"))));
                foreach (var p in root.GetProperty("painted").EnumerateArray()) painted.Add(p.GetInt32());
                foreach (var f in root.GetProperty("fighters").EnumerateObject())
                    fighters[f.Name] = new Fighter { Edge = One(f.Value.GetProperty("outline")), Skin = Colors(f.Value.GetProperty("skin")), Painted = f.Value.GetProperty("slots").GetInt32() };
            }
            catch (Exception e)
            {
                Kit.Warn($"[fighter glow] {Path.GetFileName(file)}: {e.Message}");
                glows.Clear();
                return false;
            }
            Harness.Register("fighterglow", (a, tick) => "fighter glow: " + last, "fighterglow: whose outline glows, or face has another color, and in which colors");
            Kit.Info($"[fighter glow] {glows.Count} glows, {faces.Count} faces, {fighters.Count} fighters");
            return true;
        }

        static Color One(JsonElement c) => new Color(c[0].GetInt32() / 255f, c[1].GetInt32() / 255f, c[2].GetInt32() / 255f, 1f);
        static Color[] Colors(JsonElement list) => list.EnumerateArray().Select(One).ToArray();

        public static void Tick()
        {
            if (glows.Count == 0) return;
            try
            {
                var battle = BattlePlugManager.Instance();
                if (battle == null || !battle.IsBattle()) { colored.Clear(); return; }
                var said = new List<string>();
                foreach (var unit in BattleProbes.Players()) Paint(unit, said);
                last = said.Count == 0 ? "nobody" : string.Join("; ", said);
            }
            catch (Exception e) { Hooks.WarnOnce("fighter glow", e); }
        }

        static void Paint(BattleUnitData unit, List<string> said)
        {
            var who = unit.TryCast<BattlePlayerData>()?.ownedCharacterData;
            var list = BattleProbes.Conditions(unit);
            if (who == null || list == null || !fighters.TryGetValue($"{who.characterStatusId}_{who.JobId}", out var fighter)) return;
            var on = new HashSet<int>();
            foreach (var c in list) on.Add((int)c);
            bool games = on.Overlaps(painted);

            // the glow rises and falls once in `period`; the outline keeps what it has of each color
            float at = Time.time / period % 1f, height = 1f - Math.Abs(2f * at - 1f);
            var light = Vector3.zero;
            foreach (var g in glows) if (on.Contains(g.Condition)) light += g.Color;
            bool edge = light != Vector3.zero && !(games && fighter.Painted >= Outline);
            var face = games ? null : faces.Where(f => on.Contains(f.Condition)).Select(f => f.After).FirstOrDefault();

            var renderer = unit.BattleUnitDataInfo.BattleSpriteEntity?.CharacterSR?.GetComponent<MeshRenderer>();
            if (renderer == null) return;
            var material = renderer.material;
            if (material == null) return;
            if (!edge && face == null)
            {
                if (colored.Remove(material.Pointer)) Leave(material, games);
                return;
            }
            bool faced = colored.TryGetValue(material.Pointer, out bool was) && was;
            if (!games && (face != null || faced || !colored.ContainsKey(material.Pointer)))
                for (int n = 1; n < Outline; n++)
                    Slot(material, n, face != null && n <= face.Length && n <= fighter.Skin.Length ? (fighter.Skin[n - 1], face[n - 1]) : (Unused, Unused));
            colored[material.Pointer] = face != null;
            var glow = new Color(Math.Max(fighter.Edge.r, Math.Min(1f, light.x * height)), Math.Max(fighter.Edge.g, Math.Min(1f, light.y * height)),
                Math.Max(fighter.Edge.b, Math.Min(1f, light.z * height)), 1f);
            if (!(games && fighter.Painted >= Outline)) Slot(material, Outline, edge ? (fighter.Edge, glow) : (Unused, Unused));
            material.SetInt(Enable, 1);
            material.EnableKeyword(Keyword);
            said.Add($"{who.Name}{(edge ? $" outline {(int)(glow.r * 255)},{(int)(glow.g * 255)},{(int)(glow.b * 255)}" : "")}{(face != null ? " face" : "")}");
        }

        static void Slot(Material material, int n, (Color From, Color To) color)
        {
            material.SetFloat($"_OverrideSkinWeight{n}", 1f);
            material.SetColor($"_TargetSkinColor{n}", color.From);
            material.SetColor($"_OverrideSkinColor{n}", color.To);
        }

        // as the game had it: off, unless it paints this fighter itself
        static void Leave(Material material, bool games)
        {
            if (games) { Slot(material, Outline, (Unused, Unused)); return; }
            for (int n = 1; n <= Slots; n++) Slot(material, n, (Unused, Unused));
            material.SetInt(Enable, 0);
            material.DisableKeyword(Keyword);
        }
    }
}
#endif
