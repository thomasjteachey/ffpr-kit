using System;
using System.Collections.Generic;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Net;
using System.Net.Http;
using System.Threading;
using System.Threading.Tasks;
using PrKit.Events;
using PrKit.Multiworld;

// PrKit/Multiworld: the Archipelago client and a mod's session against a room's server in this process (ApTestServer),
// and the web host's room page as text. No network, no Archipelago.
static class MultiworldChecks
{
    static void True(bool ok, string what) { if (!ok) throw new Exception(what); }
    static void Eq<T>(T want, T got, string what) =>
        True(EqualityComparer<T>.Default.Equals(want, got), $"{what}: want {want}, got {got}");

    static bool Wait(Func<bool> ok, double seconds = 8)
    {
        for (var end = DateTime.UtcNow.AddSeconds(seconds); DateTime.UtcNow < end; Thread.Sleep(10)) if (ok()) return true;
        return ok();
    }

    // two players: Me (Our Game: Sword 1, Potion 2, Key 3; Cave 101, Tower 102, Shop 103) and Bob (Other: Hook 1; Hill 101)
    static ApTestServer Room(string password = "")
    {
        var s = new ApTestServer { Password = password };
        s.Names["Our Game"] = (new Dictionary<string, long> { ["Sword"] = 1, ["Potion"] = 2, ["Key"] = 3 },
                               new Dictionary<string, long> { ["Cave"] = 101, ["Tower"] = 102, ["Shop"] = 103 });
        s.Names["Other"] = (new Dictionary<string, long> { ["Hook"] = 1 }, new Dictionary<string, long> { ["Hill"] = 101 });
        var me = new ApTestServer.Slot { Number = 1, Name = "Me", Game = "Our Game", Data = new { mode = 2, starts = new[] { "Sword" } } };
        var bob = new ApTestServer.Slot { Number = 2, Name = "Bob", Game = "Other" };
        me.Holds[101] = new ApClient.NetItem { Item = 1, Player = 2, Flags = 1 };     // Bob's Hook
        me.Holds[102] = new ApClient.NetItem { Item = 2, Player = 1 };                // our Potion
        me.Holds[103] = new ApClient.NetItem { Item = 3, Player = 1, Flags = 1 };     // our Key
        bob.Holds[101] = new ApClient.NetItem { Item = 1, Player = 1, Flags = 2 };    // our Sword
        s.Slots.Add(me);
        s.Slots.Add(bob);
        s.Start();
        return s;
    }

    static ApClient Client(ApTestServer s, string slot = "Me", string game = "Our Game", string password = "") =>
        new ApClient { Game = game, Host = "localhost", Port = s.Port, Slot = slot, Password = password };

    public static void Protocol()
    {
        Eq("ws://localhost:38281 wss://localhost:38281", string.Join(" ", ApClient.Urls("localhost", 38281)), "a local address: ws first");
        Eq("wss://archipelago.gg:38281", ApClient.Urls("archipelago.gg", 38281)[0], "a server: wss first");
        Eq("ws://archipelago.gg:51234", ApClient.Urls("archipelago.gg:51234", 38281)[1], "host:port");
        Eq("wss://example.org:4000", ApClient.Urls("wss://example.org:4000", 38281).Single(), "a full address as typed");
        var c = new ApClient();
        c.Handle("[{\"cmd\":\"ReceivedItems\",\"index\":0,\"items\":[{\"item\":1,\"location\":5,\"player\":2,\"flags\":1}]}]").Wait();
        c.Handle("[{\"cmd\":\"ReceivedItems\",\"index\":1,\"items\":[{\"item\":2,\"location\":6,\"player\":2,\"flags\":0}]}]").Wait();
        c.Handle("[{\"cmd\":\"ReceivedItems\",\"index\":1,\"items\":[{\"item\":2,\"location\":6,\"player\":2},{\"item\":3,\"location\":7,\"player\":2}]}]").Wait();
        Eq("1 2 3", string.Join(" ", c.Received.Select(i => i.Item)), "items by index: an overlapping resend adds only the new");
        True(ApClient.FoundHere(new ApClient.NetItem { Player = 1, Location = 5 }, 1) && !ApClient.FoundHere(new ApClient.NetItem { Player = 1, Location = -2 }, 1)
             && !ApClient.FoundHere(new ApClient.NetItem { Player = 2, Location = 5 }, 1), "our own item at our own check, and nothing else");
    }

    public static void Client()
    {
        using var room = Room("secret");
        ApClient me = Client(room, password: "secret"), bob = Client(room, "Bob", "Other", "secret"), wrong = Client(room, password: "x");
        me.WantSlotData = true;
        try
        {
            me.Start(); bob.Start(); wrong.Start();
            True(Wait(() => me.State == "connected" && bob.State == "connected"), $"both connect ({me.State} {me.LastError} / {bob.State})");
            Eq(2, me.SlotData.Value.GetProperty("mode").GetInt32(), "the slot's data, asked for");
            True(bob.SlotData == null, "not asked for: none");
            True(Wait(() => wrong.State == "refused") && wrong.LastError == "InvalidPassword", $"a wrong password is refused ({wrong.State} {wrong.LastError})");
            Eq(101L, me.LocationId("Cave"), "a location by name");
            me.Scout(new long[] { 101 });
            True(Wait(() => me.Scouted(101) != null) && me.NameFor(me.Scouted(101)) == "Hook", "someone else's item, by its game's name");
            me.Check(new long[] { 101, 103 });
            True(Wait(() => bob.ReceivedCount == 1 && me.ReceivedCount == 1), "each owner gets what the checks held");
            bob.Check(new long[] { 101 });
            True(Wait(() => me.ReceivedCount == 2) && me.OurItemName(me.Received[1].Item) == "Sword", "ours arrives from Bob");
            // the server goes away and comes back at the same port; a check made meanwhile goes out
            int port = room.Port, asked = 0;
            me.FindPort = () => { asked++; return Task.FromResult(port); };
            room.Stop();
            True(Wait(() => me.State != "connected"), "the lost connection is noticed");
            me.Check(new long[] { 102 });
            Eq(1, me.PendingCount, "a check waits");
            me.Goal();
            room.Start(port);
            True(Wait(() => me.State == "connected" && room.HasChecked("Me", 102) && me.PendingCount == 0, 25), "reconnects by itself and sends it");
            True(Wait(() => room["Me"].Goal), "and the goal");
            True(asked > 0 && me.Port == port, "it asked where the room is now");
            me.FindPort = null;
            Eq(3, me.ReceivedCount, "the whole list again, each item once");
        }
        finally { me.Stop(); bob.Stop(); wrong.Stop(); }
    }

    public static void SlotReader()
    {
        using var room = Room();
        var slot = ApSlot.Read(Client(room)).GetAwaiter().GetResult();
        Eq("1/12345678901234567890/2", $"{slot.Player}/{slot.Seed}/{slot.SlotData.GetProperty("mode").GetInt32()}", "who, which multiworld, its options");
        Eq("Cave=Bob's Hook, Tower=Me's Potion, Shop=Me's Key",
           string.Join(", ", slot.Placements.Select(p => $"{p.LocationName}={p.PlayerName}'s {p.ItemName}")), "what is where");
        var json = slot.ToJson();
        True(json.StartsWith("{\"game\":\"Our Game\",\"seed\":\"12345678901234567890\",\"slot\":\"Me\",\"player\":1,\"slotData\":{\"mode\":2") &&
             json.Contains("\"placements\":[{\"location\":101,\"locationName\":\"Cave\",\"item\":1,\"itemName\":\"Hook\",\"player\":2,\"playerName\":\"Bob\""),
             "as a file for the generator: " + json);
        using (var copy = ApTestServer.Of(json))
        {
            copy.Start();
            var again = ApSlot.Read(Client(copy)).GetAwaiter().GetResult();
            Eq(json, again.ToJson(), "a test server made of that file says the same");
        }
        True(Wait(() => room.PeerCount == 0), "the connection is closed after");
        try { ApSlot.Read(Client(room, "Nobody")).GetAwaiter().GetResult(); throw new Exception("a wrong name was read"); }
        catch (InvalidOperationException e) { True(e.Message.Contains("no player of that name"), e.Message); }
    }

    public static void Join()
    {
        using var room = Room("secret");
        var join = new ApJoin(new ApGame("Our Game", "Ours"));
        ApJoin.Joined got = null;
        string error = null;
        bool Ends() => Wait(() => join.Take(out got, out error));
        join.Direct("localhost", room.Port, "Me", "secret");
        True(join.Running && join.Status != "", "it says what it waits for");
        True(Ends() && error == null && got.Slot.Placements.Count == 3 && got.Port == room.Port, $"a typed server and slot: {error}");
        Eq(ApJoin.SeedName("12345678901234567890", 1), got.Seed, "the seed's name comes from the multiworld and the player");
        True(ApJoin.SeedName("1", 1) != ApJoin.SeedName("1", 2) && ApJoin.SeedName("1", 1) != ApJoin.SeedName("2", 1), "each its own");
        True(!got.Slot.ToJson().Contains("secret"), "the password isn't in what is kept");
        True(!join.Running && !join.Take(out _, out _), "taken once");
        join.Direct("localhost", room.Port, "Me", "wrong");
        True(Ends() && got == null && error.Contains("password"), $"a wrong password, in words: {error}");
        try { join.Open("https://example.org/room/x"); throw new Exception("a link that is no room's was opened"); }
        catch (InvalidDataException e) { True(e.Message.Contains("archipelago.gg") && !join.Running, e.Message); }
    }

    const string RoomJson = """
        {"game": "G", "seed": "s", "slot": "Me", "player": 1, "goal": "pianos", "pianos": [90, 91], "also": {"12647210": 12647208},
         "closed": {"40": "The Castle"},
         "locations": {
          "1001": {"address": 12647208, "item": 5, "line": "Sword", "own": true},
          "1002": {"address": 13709842, "item": 6, "line": "Key", "own": true, "gone": 40},
          "1003": {"address": 13709846, "item": 1, "line": "Bob's Hook", "gone": 40},
          "1004": {"address": 12647408, "item": 5, "line": "Sword", "own": true, "bit": 70, "name": "The Dragon", "by_plugin": true},
          "1005": {"address": 12647300, "item": 5, "line": "Sword", "own": true}},
         "items": {"5": {"name": "Sword", "kind": "item", "ops": [{"op": "GetItem", "i": [60, 1], "s": []}], "bits": []}, "6": {"name": "Key", "kind": "key"}}}
        """;
    const string RoomTrack = """
        {"key_items": [], "checks": [{"slot": 60, "address": 12647208, "marks": [[50, 1]]}, {"slot": 61, "address": 12647210, "marks": [[51, 1]]}],
         "chests": [{"chest": 1, "address": 13709842, "flags": [7]}, {"chest": 2, "address": 13709846, "flags": [8]}], "worlds": []}
        """;

    // a port's room.json: which places are taken, which closed with their contents left, what the plugin gives
    public static void Room_Places()
    {
        var bits = new HashSet<int>(); var flags = new HashSet<int>();
        var track = PortChecks.Parse(RoomTrack);
        track.Bit = bits.Contains; track.Flag = flags.Contains;
        var room = PortRoom.Parse(RoomJson, track);
        room.Bit = bits.Contains;
        string Of(Func<PortRoom.Place, bool> f) => string.Join(" ", room.Places.Values.Where(f).Select(p => p.Key));
        Eq("1005", Of(p => !p.Known), "a place nothing tells of");
        Eq("|", Of(room.Taken) + "|" + Of(room.Closed), "a new game");
        flags.Add(8); bits.Add(51);
        Eq("1001 1003", Of(room.Taken), "the second of two that are one place; an opened chest");
        bits.Add(40);
        Eq("1002", Of(room.Closed), "left behind when the castle closed, and not the one that was taken");
        bits.Add(70);
        Eq("1002 1004", Of(room.PluginGives), "ours that no place gives: the one left behind, the boss's");
        True(!room.PianosDone && bits.Add(90) && bits.Add(91) && room.PianosDone, "a goal that is a set of story bits");
        Eq("The Castle/Sword", room.ClosedBy[40] + "/" + room.Items[5].Name, "names");

        var r = new RoomRecord { Room = "ap-1-p1", Applied = 12 };
        r.Given.Add("1004");
        var back = RoomRecord.Parse(r.Serialize());
        Eq("ap-1-p1/12/1004", $"{back.Room}/{back.Applied}/{string.Join(",", back.Given)}", "kept with the save");
        True(back.For("ap-1-p1") == back && back.For("ap-2-p1").Applied == 0, "another room's record counts for nothing");
        Eq(0, RoomRecord.Parse(null).Applied, "a save without one");
    }

    // a game that is only fields: its save is (Applied, bag)
    sealed class Game : ApSession
    {
        public ApTestServer Room; public string Id = "s1", File;
        public bool Loaded, Busy; public int Count;
        public readonly List<string> Bag = new List<string>(), Shown = new List<string>(), Done = new List<string>();
        protected override string Seed => Id;
        protected override string SlotName => "Me";
        protected override ApClient NewClient() => MultiworldChecks.Client(Room);
        protected override string PendingFile => File;
        protected override bool Playing => Loaded;
        protected override bool CanReceive => !Busy;
        protected override int Applied { get => Count; set => Count = value; }
        protected override long LocationId(ApClient c, string key) => c.LocationId(key);
        protected override IEnumerable<string> DoneInSave() => Done;
        protected override IEnumerable<string> ToScout() => new[] { "Cave" };
        protected override string Give(ApClient c, ApClient.NetItem i)
        {
            if (ApClient.FoundHere(i, c.MySlot)) return null;
            if (i.Item == 99) throw new Exception("no such thing");
            Bag.Add(c.OurItemName(i.Item));
            return $"{c.OurItemName(i.Item)} from {c.PlayerOf(i.Player).Alias}";
        }
        protected override void Show(string text) => Shown.Add(text);
        protected override void Log(string line) { }
        public string Has => string.Join(" ", Bag);
    }

    public static void Session()
    {
        using var room = Room();
        var file = Path.Combine(Path.GetTempPath(), "prkit-ap-" + Guid.NewGuid().ToString("N") + ".json");
        var g = new Game { Room = room, File = file };
        double now = 0;
        bool Until(Func<bool> ok, double seconds = 8) => Wait(() => { g.Update(now += 0.1); return ok(); }, seconds);
        try
        {
            // a check before anything connected: kept, and in the file
            g.Checked("Cave");
            True(File.ReadAllText(file).Contains("Cave"), "a check made offline is in the file");
            g.Update(now += 1);
            True(g.Client == null, "nothing connects at the title");

            g.Busy = true;
            g.Loaded = true;
            room.Send("Me", 1, 2, 101);
            True(Until(() => g.Client?.State == "connected"), "a loaded game connects by itself");
            True(Until(() => room.HasChecked("Me", 101)), "the offline check goes out");
            True(Until(() => g.At(101) == "Bob's Hook"), "the item at our location, for its line");
            for (int i = 0; i < 20; i++) g.Update(now += 0.1);
            Eq("", g.Has, "nothing is given while the game is busy");
            g.Busy = false;
            True(Until(() => g.Count == 1), "given once it isn't");
            Eq("Sword", g.Has, "the item");
            Eq("Sword from Bob", g.Shown.Single(), "and whose find it was");

            // our own item at our own check: the game gave it there
            g.Checked("Tower");
            True(Until(() => g.Count == 2), "its echo counts");
            Eq("Sword", g.Has, "but gives nothing twice");

            // several at once, one the game can't take
            room.Send("Me", 2, 2, 5); room.Send("Me", 99); room.Send("Me", 3);
            True(Until(() => g.Count == 5), "the ones after a bad one still come");
            Eq("Sword Potion Key", g.Has, "each once, in order");

            // an older save: the count it was saved with, what it lacks comes again
            g.Count = 1; g.Bag.RemoveRange(1, 2);
            True(Until(() => g.Count == 5) && g.Has == "Sword Potion Key", $"an older save catches up ({g.Has})");

            // what a save has done goes out at a connection, whatever the file says
            g.Done.Add("Shop");
            int before = room.Connections;
            room.Drop();
            True(Until(() => room.Connections > before && room.HasChecked("Me", 103), 25), "the save's own checks are sent on reconnecting");
            Eq("Sword Potion Key", g.Has, "a reconnection gives nothing again");

            // the goal, with the server away and the game closed after
            room.Stop();
            g.Goal();
            g.Disconnect();
            for (int i = 0; i < 5; i++) g.Update(now += 1);
            True(g.Client == null, "Disconnect stays disconnected");
            room.Start(room.Port);
            g = new Game { Room = room, File = file, Loaded = true, Count = 6, Busy = true };
            True(Until(() => room["Me"].Goal, 25), "the goal goes out in the next run");
            True(g.GoalDone, "and is known done");

            // another seed made active ends the connection
            g.Id = null;
            g.Update(now += 1);
            True(g.Client == null, "no multiworld seed: no connection");
        }
        finally { g.Disconnect(); File.Delete(file); }
    }

    public static void WebRoom()
    {
        const string id = "0123456789ABCDEFGHIJKL";
        var plain = new ApGame("Our Game", "Our");
        var patched = new ApGame("Our Game", "Our", new ApGame.PatchFile(".apour", "seed.json"));
        var uri = ApWebRoom.RoomUri($" archipelago.gg/room/{id}/?source=share ");
        Eq($"https://archipelago.gg/room/{id}", uri.AbsoluteUri, "a pasted link");
        True(ApWebRoom.IsRoomLink($"https://archipelago.gg/room/{id}") && !ApWebRoom.IsRoomLink($"https://archipelago.gg.example.com/room/{id}")
             && !ApWebRoom.IsRoomLink("localhost:38281") && !ApWebRoom.IsRoomLink(null), "only the site's room links");
        string html = $@"<table>
            <tr><td>1</td><td><a href='archipelago://Me@archipelago.gg'>Me</a></td><td>Our Game</td><td><a href='/dl_patch/{id}/472'>Download</a></td></tr>
            <tr><td>2</td><td>Bob</td><td>Other</td><td>No file to download for this game.</td></tr>
            <tr><td>3</td><td>Ann &amp; Joe</td><td>Our Game</td><td>No file to download for this game.</td></tr></table>";
        Eq("Me, Ann & Joe", string.Join(", ", ApWebRoom.Read(uri, plain, html).Players.Select(p => p.Name)), "our slots, download or not");
        Eq("Me", string.Join(", ", ApWebRoom.Read(uri, patched, html).Players.Select(p => p.Name)), "with a patch: those that have one");
        try { ApWebRoom.Read(uri, new ApGame("Third", "Third"), html); throw new Exception("a room without the game was read"); }
        catch (InvalidDataException e) { True(e.Message == "This room has no Third slot.", e.Message); }

        byte[] Patch(string game)
        {
            using var stream = new MemoryStream();
            using (var zip = new ZipArchive(stream, ZipArchiveMode.Create, true))
            {
                using (var w = new StreamWriter(zip.CreateEntry("archipelago.json").Open())) w.Write($"{{\"game\":\"{game}\",\"player_name\":\"Me\",\"player\":1}}");
                using var d = new StreamWriter(zip.CreateEntry("seed.json").Open());
                d.Write("{}");
            }
            return stream.ToArray();
        }
        var bytes = Patch("Our Game");
        int asked = 0;
        using var http = new HttpClient(new Answers(r =>
            r.RequestUri.AbsolutePath == $"/room/{id}" ? new StringContent(html)
            : r.RequestUri.AbsolutePath == $"/api/room_status/{id}" ? new StringContent(++asked == 1 ? "{\"last_port\":-1}" : "{\"last_port\":62176}")
            : new ByteArrayContent(bytes)));
        var room = ApWebRoom.Open(uri, patched, http).GetAwaiter().GetResult();
        Eq(62176, room.Port(http).GetAwaiter().GetResult(), "the port, once the room runs");
        var folder = Path.Combine(Path.GetTempPath(), "prkit-ap-room-" + Guid.NewGuid().ToString("N"));
        try
        {
            var got = room.Fetch(room.Players[0], folder, http).GetAwaiter().GetResult();
            Eq(room.SeedName(room.Players[0]) + ".apour", Path.GetFileName(got.Path), "the same file name each time");
            bytes = Patch("Other");
            try { room.Fetch(room.Players[0], folder, http).GetAwaiter().GetResult(); throw new Exception("another game's patch was taken"); }
            catch (InvalidDataException) { }
            Eq(1, Directory.GetFiles(folder).Length, "nothing left behind by it");
        }
        finally { if (Directory.Exists(folder)) Directory.Delete(folder, true); }
    }

    sealed class Answers : HttpMessageHandler
    {
        readonly Func<HttpRequestMessage, HttpContent> answer;
        public Answers(Func<HttpRequestMessage, HttpContent> answer) => this.answer = answer;
        protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage r, CancellationToken t) =>
            Task.FromResult(new HttpResponseMessage(HttpStatusCode.OK) { Content = answer(r) });
    }
}
