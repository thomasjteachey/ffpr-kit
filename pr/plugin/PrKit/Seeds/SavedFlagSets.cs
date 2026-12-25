using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;

namespace PrKit.Seeds
{
    // The player's own flag sets, kept by name beside the mod's presets (the seed screen's Preset row; "Save these flags as
    // a set"): each has the flag string and whatever else the mod's screen sends with a seed (SeedScreen.ExtraArgs, such as
    // a mode). One small file in the seeds' folder, which no update of the mod carries, so they outlast one.
    public sealed class SavedFlagSets
    {
        public sealed class Item
        {
            public string Name = "", Flags = "";
            public Dictionary<string, string> Extra = new Dictionary<string, string>();
        }

        public const int NameLength = 40;
        readonly string path;
        readonly List<Item> items = new List<Item>();
        public IReadOnlyList<Item> Items => items;
        public string Error;          // the file couldn't be read or written: what happened

        public SavedFlagSets(string file)
        {
            path = file;
            try
            {
                if (!File.Exists(path)) return;
                using var doc = JsonDocument.Parse(File.ReadAllText(path));
                foreach (var e in doc.RootElement.EnumerateArray())
                {
                    var item = new Item { Name = e.GetProperty("name").GetString() ?? "", Flags = e.GetProperty("flags").GetString() ?? "" };
                    if (e.TryGetProperty("extra", out var extra) && extra.ValueKind == JsonValueKind.Object)
                        foreach (var p in extra.EnumerateObject()) item.Extra[p.Name] = p.Value.GetString() ?? "";
                    if (item.Name != "") items.Add(item);
                }
            }
            catch (Exception e)
            {
                // never written over: the player may still want what is in it
                Error = $"the saved flag sets can't be read ({Path.GetFileName(path)}: {e.Message})";
            }
        }

        public Item Find(string name) => items.Find(x => string.Equals(x.Name, name, StringComparison.OrdinalIgnoreCase));

        // null: saved (over a set of the same name); else why not
        public string Save(string name, string flags, IEnumerable<(string Name, string Value)> extra)
        {
            name = (name ?? "").Trim();
            if (name == "") return "A flag set needs a name.";
            if (name.Length > NameLength) name = name.Substring(0, NameLength).Trim();
            if (Error != null) return Error;
            var item = Find(name);
            if (item == null) items.Add(item = new Item());
            item.Name = name;
            item.Flags = flags;
            item.Extra = (extra ?? Array.Empty<(string, string)>()).ToDictionary(x => x.Name, x => x.Value ?? "");
            return Write();
        }

        public string Delete(string name)
        {
            if (Error != null) return Error;
            var item = Find(name);
            if (item == null) return $"There is no flag set {name}.";
            items.Remove(item);
            return Write();
        }

        string Write()
        {
            try
            {
                Directory.CreateDirectory(Path.GetDirectoryName(path));
                var text = JsonSerializer.Serialize(items.Select(x => new Dictionary<string, object>
                    { ["name"] = x.Name, ["flags"] = x.Flags, ["extra"] = x.Extra }), new JsonSerializerOptions { WriteIndented = true });
                File.WriteAllText(path + ".new", text);
                File.Move(path + ".new", path, true);
                return null;
            }
            catch (Exception e) { return $"The flag set couldn't be saved: {e.Message}"; }
        }
    }
}
