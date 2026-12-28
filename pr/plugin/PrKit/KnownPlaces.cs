using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
using Last.Data.Master;
using Last.Interpreter;
using Last.Management;

namespace PrKit
{
    // The places on the map menu the party has been to. The game's own rooms set a place's flag (gps_point's map_flag) in their
    // load scripts; a mod's rooms have none that does, and a room of the game's that is another place now sets the old one's.
    // So the flags go by the room's row in map.csv: whatever the party walks in, its area is known from then on.
    //
    //   KnownPlaces.Load(file);      in the plugin's Load: {"visited": {"<area id>": [flags of ScenarioFlag4]}} (map_menu.json)
    //   KnownPlaces.Tick();          once a frame
    public static class KnownPlaces
    {
        static readonly Dictionary<int, int[]> flags = new Dictionary<int, int[]>();
        static int seen = -1;
        public static string Status = "none";

        public static string Load(string file)
        {
            flags.Clear();
            seen = -1;
            if (!File.Exists(file)) return Status = "none";
            try
            {
                using var doc = JsonDocument.Parse(File.ReadAllText(file));
                foreach (var row in doc.RootElement.GetProperty("visited").EnumerateObject())
                    flags[int.Parse(row.Name)] = row.Value.EnumerateArray().Select(f => f.GetInt32()).ToArray();
                return Status = $"{flags.Count} places";
            }
            catch (Exception e)
            {
                Kit.Warn($"[places] {Path.GetFileName(file)}: {e.Message}");
                return Status = "bad file";
            }
        }

        public static void Tick()
        {
            if (flags.Count == 0 || !(FieldMaps.Active is { } here) || here.Revision == seen) return;
            try
            {
                var store = DataStorage.Instance;
                var room = MasterManager.Instance?.GetData<Map>(here.MapId);
                if (store == null || room == null) return;
                seen = here.Revision;
                if (!flags.TryGetValue(room.AreaId, out var mine)) return;
                foreach (int f in mine) store.Set(DataStorage.Category.kScenarioFlag4, f, 1);
                Status = $"{flags.Count} places; area {room.AreaId} made known ({string.Join(" ", mine)})";
            }
            catch (Exception e) { Hooks.WarnOnce("known-places", e); }
        }
    }
}
