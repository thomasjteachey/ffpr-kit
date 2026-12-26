using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;

namespace PrKit.Multiworld
{
    // What a slot of a room holds, asked of the room's server: its options (slot data) and the item at each of its
    // locations. For a mod that makes its seed from that instead of from the patch file its world's players download.
    // One connection, closed when the answers are in.
    public sealed class ApSlot
    {
        public sealed class Placement
        {
            public long Location { get; set; }
            public string LocationName { get; set; }
            public long Item { get; set; }
            public string ItemName { get; set; }
            public int Player { get; set; }
            public string PlayerName { get; set; }
            public string Game { get; set; }
            public int Flags { get; set; }                 // 1: progression, 2: useful, 4: a trap
        }

        public string Game { get; set; }
        public string Seed { get; set; }                   // the multiworld's seed name
        public string Slot { get; set; }
        public int Player { get; set; }
        public JsonElement SlotData { get; set; }
        public List<Placement> Placements { get; set; } = new List<Placement>();

        // {"game", "seed", "slot", "player", "slotData", "placements": [{"location", "locationName", "item", ...}]}
        public string ToJson() => JsonSerializer.Serialize(this, new JsonSerializerOptions { PropertyNamingPolicy = JsonNamingPolicy.CamelCase });

        // client: where and as whom, not started (its Game is the world's); throws with what to tell the player
        public static async Task<ApSlot> Read(ApClient client, double seconds = 40)
        {
            client.WantSlotData = true;
            client.Start();
            try
            {
                var end = DateTime.UtcNow.AddSeconds(seconds);
                await Until(() => client.State == "connected", client, end, "the room's server didn't answer").ConfigureAwait(false);
                if (client.SlotData == null) throw new InvalidOperationException("the room sent no settings for this slot");
                var all = client.Locations;
                client.Scout(all);
                await Until(() => client.ScoutedCount >= all.Count, client, end, "the room didn't say what is at each location").ConfigureAwait(false);
                return new ApSlot
                {
                    Game = client.Game, Seed = client.SeedName, Slot = client.Slot, Player = client.MySlot, SlotData = client.SlotData.Value,
                    Placements = all.OrderBy(l => l).Select(l =>
                    {
                        var i = client.Scouted(l);
                        var who = client.PlayerOf(i.Player);
                        return new Placement
                        {
                            Location = l, LocationName = client.LocationName(client.Game, l), Item = i.Item, ItemName = client.NameFor(i),
                            Player = i.Player, PlayerName = who.Alias, Game = who.Game, Flags = i.Flags,
                        };
                    }).ToList(),
                };
            }
            finally { client.Stop(); }
        }

        static async Task Until(Func<bool> done, ApClient client, DateTime end, string otherwise)
        {
            while (!done())
            {
                if (client.State == "refused") throw new InvalidOperationException(Refusal(client.LastError));
                if (DateTime.UtcNow > end)
                    throw new TimeoutException(otherwise + (client.LastError != "" ? $" ({client.LastError})" : ""));
                await Task.Delay(50).ConfigureAwait(false);
            }
        }

        // the protocol's refusals in words
        public static string Refusal(string error)
        {
            if (error.Contains("InvalidPassword")) return "the room needs its password (or another one than this)";
            if (error.Contains("InvalidSlot")) return "the room has no player of that name";
            if (error.Contains("InvalidGame")) return "that player plays another game";
            if (error.Contains("IncompatibleVersion")) return "the room's server is too new or too old for this version";
            return "the room refused: " + error;
        }
    }
}
