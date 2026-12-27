using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Net;
using System.Net.WebSockets;
using System.Text;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;

namespace PrKit.Multiworld
{
    // A room's server for tests, in this process and only on this computer: the parts of the protocol ApClient uses, with
    // one multiworld described in code. PrKit.Tests runs the client and session against it, and a mod's harness runs its
    // game against it (no Archipelago needed on the test machine). Nothing starts it outside a test.
    public sealed class ApTestServer : IDisposable
    {
        public sealed class Slot
        {
            public int Number; public string Name, Game;
            public object Data;                                              // its slot_data
            public readonly Dictionary<long, ApClient.NetItem> Holds = new Dictionary<long, ApClient.NetItem>();   // location -> item (Player: whose)
            public readonly List<ApClient.NetItem> Received = new List<ApClient.NetItem>();
            public readonly SortedSet<long> Checked = new SortedSet<long>();
            public bool Goal;
        }

        sealed class Peer { public WebSocket Socket; public Slot Slot; public readonly SemaphoreSlim Lock = new SemaphoreSlim(1, 1); }

        public readonly List<Slot> Slots = new List<Slot>();
        // the games' names: game -> (item name -> id, location name -> id)
        public readonly Dictionary<string, (Dictionary<string, long> Items, Dictionary<string, long> Locations)> Names =
            new Dictionary<string, (Dictionary<string, long>, Dictionary<string, long>)>();
        public string Password = "", SeedName = "12345678901234567890";
        public int Port { get; private set; }
        public int Connections { get; private set; }                         // Connected answers given
        public readonly List<string> Heard = new List<string>();             // the commands received, by name

        readonly object gate = new object();
        readonly List<Peer> peers = new List<Peer>();
        HttpListener listener;

        public Slot this[string name] => Slots.First(s => s.Name == name);
        public int PeerCount { get { lock (gate) return peers.Count(p => p.Slot != null); } }

        // one slot as ApSlot writes it (ToJson), and a slot for each player its things belong to
        public static ApTestServer Of(string slotJson)
        {
            using var doc = JsonDocument.Parse(slotJson);
            var r = doc.RootElement;
            var s = new ApTestServer { SeedName = r.GetProperty("seed").GetString() };
            var me = new Slot
            {
                Number = r.GetProperty("player").GetInt32(), Name = r.GetProperty("slot").GetString(), Game = r.GetProperty("game").GetString(),
                Data = r.GetProperty("slotData").Clone(),
            };
            s.Slots.Add(me);
            (Dictionary<string, long> Items, Dictionary<string, long> Locations) Of(string game)
            {
                if (!s.Names.TryGetValue(game, out var n)) s.Names[game] = n = (new Dictionary<string, long>(), new Dictionary<string, long>());
                return n;
            }
            foreach (var p in r.GetProperty("placements").EnumerateArray())
            {
                int who = p.GetProperty("player").GetInt32();
                long at = p.GetProperty("location").GetInt64(), item = p.GetProperty("item").GetInt64();
                string game = p.GetProperty("game").GetString(), where = p.GetProperty("locationName").GetString();
                if (s.Slots.All(x => x.Number != who)) s.Slots.Add(new Slot { Number = who, Name = p.GetProperty("playerName").GetString(), Game = game });
                me.Holds[at] = new ApClient.NetItem { Item = item, Player = who, Location = at, Flags = p.GetProperty("flags").GetInt32() };
                Of(game).Items[p.GetProperty("itemName").GetString()] = item;
                var here = Of(me.Game).Locations;
                here[here.TryGetValue(where, out long other) && other != at ? $"{where} ({at})" : where] = at;
            }
            return s;
        }

        // a whole room: {"seed", "slots": [{"number", "name", "game", "data", "holds": {location: [item, player, flags]},
        // "start": [item]}], "names": {game: {"items": {name: number}, "locations": {name: number}}}}: what an .archipelago
        // file holds, for a test on a computer without Archipelago
        public static ApTestServer OfRoom(string roomJson)
        {
            using var doc = JsonDocument.Parse(roomJson);
            var r = doc.RootElement;
            var s = new ApTestServer { SeedName = r.GetProperty("seed").GetString() };
            foreach (var x in r.GetProperty("slots").EnumerateArray())
            {
                var slot = new Slot
                {
                    Number = x.GetProperty("number").GetInt32(), Name = x.GetProperty("name").GetString(), Game = x.GetProperty("game").GetString(),
                    Data = x.GetProperty("data").Clone(),
                };
                foreach (var h in x.GetProperty("holds").EnumerateObject())
                    slot.Holds[long.Parse(h.Name)] = new ApClient.NetItem { Item = h.Value[0].GetInt64(), Player = h.Value[1].GetInt32(), Location = long.Parse(h.Name), Flags = h.Value[2].GetInt32() };
                foreach (var i in x.GetProperty("start").EnumerateArray())
                    slot.Received.Add(new ApClient.NetItem { Item = i.GetInt64(), Player = slot.Number, Location = -2 });
                s.Slots.Add(slot);
            }
            Dictionary<string, long> Numbers(JsonElement e) => e.EnumerateObject().ToDictionary(n => n.Name, n => n.Value.GetInt64());
            foreach (var g in r.GetProperty("names").EnumerateObject()) s.Names[g.Name] = (Numbers(g.Value.GetProperty("items")), Numbers(g.Value.GetProperty("locations")));
            return s;
        }

        // port 0: a free one; the same port again after Stop is the server coming back
        public void Start(int port = 0)
        {
            if (port == 0)
            {
                var probe = new System.Net.Sockets.TcpListener(IPAddress.Loopback, 0);
                probe.Start();
                port = ((IPEndPoint)probe.LocalEndpoint).Port;
                probe.Stop();
            }
            Port = port;
            listener = new HttpListener();
            listener.Prefixes.Add($"http://localhost:{port}/");
            listener.Start();
            _ = Accept(listener);
        }

        // the server goes away: every connection drops
        public void Stop()
        {
            try { listener?.Stop(); listener?.Close(); } catch (Exception) { }
            listener = null;
            Drop();
        }

        public void Dispose() => Stop();

        public void Drop()
        {
            List<Peer> all;
            lock (gate) { all = peers.ToList(); peers.Clear(); }
            foreach (var p in all) try { p.Socket.Abort(); } catch (Exception) { }
        }

        // an item from somewhere for a slot (location -2: the server's own gift, -1: a cheat, as Archipelago numbers them)
        public void Send(string to, long item, int from = 0, long location = -2, int flags = 0)
        {
            Slot s = this[to];
            lock (gate) s.Received.Add(new ApClient.NetItem { Item = item, Player = from, Location = location, Flags = flags });
            _ = SendItems(s, false);
        }

        public bool HasChecked(string slot, long location) { lock (gate) return this[slot].Checked.Contains(location); }

        async Task Accept(HttpListener on)
        {
            while (on.IsListening)
            {
                HttpListenerContext context;
                try { context = await on.GetContextAsync().ConfigureAwait(false); }
                catch (Exception) { return; }
                if (!context.Request.IsWebSocketRequest) { context.Response.StatusCode = 400; context.Response.Close(); continue; }
                _ = Task.Run(async () =>
                {
                    Peer peer = null;
                    try
                    {
                        peer = new Peer { Socket = (await context.AcceptWebSocketAsync(null).ConfigureAwait(false)).WebSocket };
                        lock (gate) peers.Add(peer);
                        await Serve(peer).ConfigureAwait(false);
                    }
                    catch (Exception) { }
                    finally { if (peer != null) lock (gate) peers.Remove(peer); }
                });
            }
        }

        async Task Serve(Peer peer)
        {
            await Tell(peer, new
            {
                cmd = "RoomInfo", version = new { major = 0, minor = 6, build = 3, @class = "Version" }, tags = new[] { "AP" },
                password = Password != "", games = Names.Keys.ToArray(), seed_name = SeedName, time = 0.0,
            }).ConfigureAwait(false);
            var buffer = new byte[1 << 16];
            var text = new MemoryStream();
            while (peer.Socket.State == WebSocketState.Open)
            {
                var r = await peer.Socket.ReceiveAsync(new ArraySegment<byte>(buffer), CancellationToken.None).ConfigureAwait(false);
                if (r.MessageType == WebSocketMessageType.Close) return;
                text.Write(buffer, 0, r.Count);
                if (!r.EndOfMessage) continue;
                using var doc = JsonDocument.Parse(Encoding.UTF8.GetString(text.GetBuffer(), 0, (int)text.Length));
                text.SetLength(0);
                foreach (var m in doc.RootElement.EnumerateArray()) await Handle(peer, m).ConfigureAwait(false);
            }
        }

        async Task Handle(Peer peer, JsonElement m)
        {
            var cmd = m.GetProperty("cmd").GetString();
            lock (gate) Heard.Add(cmd);
            var s = peer.Slot;
            switch (cmd)
            {
                case "GetDataPackage":
                    await Tell(peer, new
                    {
                        cmd = "DataPackage",
                        data = new { games = Names.ToDictionary(n => n.Key, n => new { item_name_to_id = n.Value.Items, location_name_to_id = n.Value.Locations, checksum = "" }) },
                    }).ConfigureAwait(false);
                    break;
                case "Connect":
                    var found = Slots.FirstOrDefault(x => x.Name == m.GetProperty("name").GetString());
                    var wrong = found == null ? "InvalidSlot" : found.Game != m.GetProperty("game").GetString() ? "InvalidGame"
                        : (m.TryGetProperty("password", out var pw) ? pw.GetString() ?? "" : "") != Password ? "InvalidPassword" : null;
                    if (wrong != null) { await Tell(peer, new { cmd = "ConnectionRefused", errors = new[] { wrong } }).ConfigureAwait(false); break; }
                    peer.Slot = found;
                    bool data = m.TryGetProperty("slot_data", out var want) && want.ValueKind == JsonValueKind.True;
                    long[] done, left;
                    lock (gate)
                    {
                        Connections++;
                        done = found.Checked.ToArray();
                        left = found.Holds.Keys.Except(found.Checked).ToArray();
                    }
                    var connected = new Dictionary<string, object>
                    {
                        ["cmd"] = "Connected", ["team"] = 0, ["slot"] = found.Number,
                        ["players"] = Slots.Select(x => new { team = 0, slot = x.Number, alias = x.Name, name = x.Name }).ToArray(),
                        ["checked_locations"] = done, ["missing_locations"] = left, ["hint_points"] = 0,
                        ["slot_info"] = Slots.ToDictionary(x => x.Number.ToString(), x => new { name = x.Name, game = x.Game, type = 1, group_members = Array.Empty<int>() }),
                    };
                    if (data) connected["slot_data"] = found.Data ?? new { };
                    await Tell(peer, connected).ConfigureAwait(false);
                    await SendItems(found, true, peer).ConfigureAwait(false);
                    break;
                case "Sync":
                    if (s != null) await SendItems(s, true, peer).ConfigureAwait(false);
                    break;
                case "LocationChecks":
                    if (s == null) break;
                    var news = new List<long>();
                    var to = new HashSet<Slot>();
                    lock (gate)
                        foreach (var l in m.GetProperty("locations").EnumerateArray().Select(x => x.GetInt64()))
                        {
                            if (!s.Holds.TryGetValue(l, out var item) || !s.Checked.Add(l)) continue;
                            news.Add(l);
                            var whose = Slots.First(x => x.Number == item.Player);
                            whose.Received.Add(new ApClient.NetItem { Item = item.Item, Location = l, Player = s.Number, Flags = item.Flags });
                            to.Add(whose);
                        }
                    foreach (var p in PeersOf(s)) await Tell(p, new { cmd = "RoomUpdate", checked_locations = news }).ConfigureAwait(false);
                    foreach (var x in to) await SendItems(x, false).ConfigureAwait(false);
                    break;
                case "LocationScouts":
                    if (s == null) break;
                    var asked = m.GetProperty("locations").EnumerateArray().Select(x => x.GetInt64()).Where(s.Holds.ContainsKey);
                    await Tell(peer, new
                    {
                        cmd = "LocationInfo",
                        locations = asked.Select(l => new { item = s.Holds[l].Item, location = l, player = s.Holds[l].Player, flags = s.Holds[l].Flags }).ToArray(),
                    }).ConfigureAwait(false);
                    break;
                case "StatusUpdate":
                    if (s == null || m.GetProperty("status").GetInt32() != 30 || s.Goal) break;
                    s.Goal = true;
                    List<Peer> everyone;
                    lock (gate) everyone = peers.Where(p => p.Slot != null).ToList();
                    foreach (var p in everyone)
                        await Tell(p, new { cmd = "PrintJSON", type = "Goal", data = new[] { new { text = $"{s.Name} (Team #1) has completed their goal." } } }).ConfigureAwait(false);
                    break;
            }
        }

        readonly Dictionary<Peer, int> told = new Dictionary<Peer, int>();    // items each peer has been sent

        async Task SendItems(Slot s, bool all, Peer only = null)
        {
            foreach (var p in only != null ? new List<Peer> { only } : PeersOf(s))
            {
                int from;
                ApClient.NetItem[] items;
                lock (gate)
                {
                    from = all || !told.TryGetValue(p, out int had) ? 0 : had;
                    items = s.Received.Skip(from).ToArray();
                    told[p] = s.Received.Count;
                }
                if (items.Length == 0 && !all) continue;
                await Tell(p, new
                {
                    cmd = "ReceivedItems", index = from,
                    items = items.Select(i => new { item = i.Item, location = i.Location, player = i.Player, flags = i.Flags }).ToArray(),
                }).ConfigureAwait(false);
            }
        }

        List<Peer> PeersOf(Slot s) { lock (gate) return peers.Where(p => p.Slot == s).ToList(); }

        static async Task Tell(Peer peer, object message)
        {
            var bytes = JsonSerializer.SerializeToUtf8Bytes(new[] { message });
            await peer.Lock.WaitAsync().ConfigureAwait(false);
            try { await peer.Socket.SendAsync(new ArraySegment<byte>(bytes), WebSocketMessageType.Text, true, CancellationToken.None).ConfigureAwait(false); }
            catch (Exception) { }
            finally { peer.Lock.Release(); }
        }
    }
}
