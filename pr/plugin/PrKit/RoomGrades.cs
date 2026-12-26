using System.Collections.Generic;
using System.Text.Json;

namespace PrKit
{
    // RoomColors' file (the kit's tools/snes_room_colors.py writes it): each room's map id, its map and its ColorGrade.
    // Rooms that are one SNES map share a grade by its name.
    public static class RoomGrades
    {
        public static List<(int Id, string Map, string Grade)> Read(string json)
        {
            using var doc = JsonDocument.Parse(json);
            var list = new List<(int, string, string)>();
            var grades = doc.RootElement.GetProperty("grades");
            foreach (var p in doc.RootElement.GetProperty("rooms").EnumerateObject())
                list.Add((int.Parse(p.Name), p.Value.GetProperty("map").GetString(),
                          grades.GetProperty(p.Value.GetProperty("grade").GetString()).GetString()));
            return list;
        }
    }
}
