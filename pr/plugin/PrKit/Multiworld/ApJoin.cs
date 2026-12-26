using System;
using System.Security.Cryptography;
using System.Text;
using System.Threading.Tasks;

namespace PrKit.Multiworld
{
    // Joining a room, for a mod that makes its seed from what the server says of a slot (ApSlot) and not from a patch file:
    // from the room's link (its page names the slots, its status the port), or from a server, port and slot typed in.
    // The work runs beside the game; the mod's screen asks for Status and takes the outcome (Take) on its own thread.
    // A room with several slots of the world waits in Rooms for the player's Pick.
    public sealed class ApJoin
    {
        // what a finished join found. Seed: the name the slot's seed is kept under, the same however the room is joined
        // (its multiworld and its player number): a room joined again finds the seed its saves are of.
        public sealed record Joined(ApSlot Slot, string Host, int Port, string Seed);

        readonly ApGame game;
        readonly Func<ApClient> client;
        Task<ApWebRoom> page;
        Task<Joined> work;
        string password = "";

        // newClient: a client of the mod's (its log); where, as whom and the world are filled in here
        public ApJoin(ApGame game, Func<ApClient> newClient = null) { this.game = game; client = newClient ?? (() => new ApClient()); }

        public ApWebRoom Room { get; private set; }              // a room whose slot the player has to pick
        public bool Running => page != null || work != null;
        public string Status => page != null ? "reading the room's page" : work != null ? "asking the room's server" : "";

        // the room's page; wrong links throw (InvalidDataException) at once
        public void Open(string link, string roomPassword = "")
        {
            if (Running) return;
            var uri = ApWebRoom.RoomUri(link);
            Room = null;
            password = roomPassword ?? "";
            page = ApWebRoom.Open(uri, game);
        }

        public void Pick(ApWebRoom.Slot slot)
        {
            if (Running || Room == null) return;
            var room = Room;
            Room = null;
            var pass = password;
            work = Task.Run(async () => await Ask(ApWebRoom.Host, await room.Port().ConfigureAwait(false), slot.Name, pass).ConfigureAwait(false));
        }

        // a server of one's own, or a room whose port and slot the player typed
        public void Direct(string host, int port, string slot, string roomPassword = "")
        {
            if (Running) return;
            Room = null;
            work = Task.Run(() => Ask(host, port, slot, roomPassword ?? ""));
        }

        // Call it now and then: true once, when a join ended. joined null: error says why.
        public bool Take(out Joined joined, out string error)
        {
            joined = null;
            error = null;
            if (page?.IsCompleted == true)
            {
                var done = page;
                page = null;
                try
                {
                    Room = done.GetAwaiter().GetResult();
                    if (Room.Players.Count == 1) Pick(Room.Players[0]);
                }
                catch (Exception e) { error = Words(e); return true; }
            }
            if (work?.IsCompleted != true) return false;
            var asked = work;
            work = null;
            try { joined = asked.GetAwaiter().GetResult(); }
            catch (Exception e) { error = Words(e); }
            return true;
        }

        async Task<Joined> Ask(string host, int port, string slot, string pass)
        {
            var c = client();
            c.Game = game.Name; c.Host = host; c.Port = port; c.Slot = slot; c.Password = pass;
            var read = await ApSlot.Read(c).ConfigureAwait(false);
            return new Joined(read, host, port, SeedName(read.Seed, read.Player));
        }

        public static string SeedName(string multiworld, int player)
        {
            var key = Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(multiworld ?? ""))).Substring(0, 12).ToLowerInvariant();
            return $"ap-{key}-p{player}";
        }

        static string Words(Exception e) => e is OperationCanceledException ? "Archipelago took too long to answer: try again" : e.Message;
    }
}
