using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json;
using HarmonyLib;

namespace PrKit.Ff6
{
    // A mod's list of the game's hard-coded item tables (tools/port_item_tables.py writes it into the mod's plugin data):
    // [{"type", "member", "kind": "id" | "array" | "dict", "key", "game": [items], "mod": [items]}], each item an
    // {"item_id", "content_id", "name"}. Claim hands them to ItemTables once; Update retries late classes.
    public static class ItemTableData
    {
        public static List<ItemTable> Read(JsonElement root)
        {
            var tables = new List<ItemTable>();
            if (root.ValueKind != JsonValueKind.Array) return tables;
            foreach (var t in root.EnumerateArray())
            {
                var kind = t.GetProperty("kind").GetString() switch
                {
                    "id" => ItemTableKind.Id,
                    "array" => ItemTableKind.Array,
                    "dict" => ItemTableKind.Dict,
                    var other => throw new FormatException($"item table kind {other}"),
                };
                int? key = t.TryGetProperty("key", out var k) && k.ValueKind == JsonValueKind.Number ? k.GetInt32() : null;
                if (kind == ItemTableKind.Dict && key == null) throw new FormatException($"{t.GetProperty("member").GetString()}: a dict table needs a key");
                tables.Add(new ItemTable(t.GetProperty("type").GetString(), t.GetProperty("member").GetString(), kind, key,
                                         Items(t.GetProperty("game")), Items(t.GetProperty("mod"))));
            }
            return tables;
        }

        static ItemRef[] Items(JsonElement list) => list.EnumerateArray().Select(i => new ItemRef(
            i.GetProperty("item_id").GetInt32(), i.GetProperty("content_id").GetInt32(),
            i.TryGetProperty("name", out var n) ? n.GetString() ?? "" : "")).ToArray();

        public static void Claim(Harmony h, string owner, IEnumerable<ItemTable> tables)
        {
            foreach (var t in tables)
            {
                try { ItemTables.Remap(h, owner, t); }
                catch (Exception e) { Hooks.WarnOnce("ItemTableData." + t.Name, e); }
            }
            foreach (var line in ItemTables.Report()) Kit.Info("[item tables] " + line);
        }
    }
}
