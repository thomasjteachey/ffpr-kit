using System.Collections.Generic;
using System.Text.Json;

namespace PrKit
{
    // RoomColors' file: ColorGrades by name (`grades`), and what takes them. Several rooms or sheets share a grade.
    public static class RoomGrades
    {
        // `rooms` (tools/snes_room_colors.py writes it): each room's map id, its map and its ColorGrade
        public static List<(int Id, string Map, string Grade)> Read(string json)
        {
            using var doc = JsonDocument.Parse(json);
            var list = new List<(int, string, string)>();
            if (!doc.RootElement.TryGetProperty("rooms", out var rooms)) return list;
            var grades = doc.RootElement.GetProperty("grades");
            foreach (var p in rooms.EnumerateObject())
                list.Add((int.Parse(p.Name), p.Value.GetProperty("map").GetString(),
                          grades.GetProperty(p.Value.GetProperty("grade").GetString()).GetString()));
            return list;
        }

        // `sheets` (tools/ff6_palettes.py writes it): each tile sheet's texture, the name of its ColorGrade and the grade
        // ("" and null: it keeps the game's colors)
        public static List<(string Texture, string Name, string Grade)> Sheets(string json)
        {
            using var doc = JsonDocument.Parse(json);
            var list = new List<(string, string, string)>();
            if (!doc.RootElement.TryGetProperty("sheets", out var sheets)) return list;
            foreach (var p in sheets.EnumerateObject())
            {
                string name = p.Value.GetString();
                list.Add((p.Name, name, name == "" ? null : doc.RootElement.GetProperty("grades").GetProperty(name).GetString()));
            }
            return list;
        }
    }
}
