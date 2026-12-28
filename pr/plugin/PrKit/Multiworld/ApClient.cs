using System;
using System.Collections.Generic;
using System.Linq;
using System.Net.WebSockets;
using System.Text;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;

namespace PrKit.Multiworld
{
    // An Archipelago client (https://github.com/ArchipelagoMW/Archipelago/blob/main/docs/network%20protocol.md):
    // JSON command arrays over a websocket. Game-free (PrKit.Tests runs it against ApTestServer); a mod's side is an
    // ApSession, which reads this object's state on the main thread. Game: the world's own name, as its server knows it.
    //   RoomInfo -> GetDataPackage (every game in the room: names for messages) -> Connect -> Connected,
    //   then ReceivedItems (index 0 = the whole list; a gap -> Sync), RoomUpdate, LocationInfo, PrintJSON.
    // Out: LocationChecks (kept until the server lists them as checked: sent again after a reconnect),
    // LocationScouts, StatusUpdate 30 (goal, sent again after a reconnect), Say.
    // The connection is retried (5 s, then up to 30 s apart) until Stop(); a refused slot or password stops it.
    // "host" alone tries wss:// then ws:// (local addresses ws:// first), as Archipelago's own clients do.
    public sealed class ApClient
    {
        public sealed class NetItem { public long Item, Location; public int Player, Flags; }
        public sealed class Player { public int Slot, Team; public string Alias = "", Name = "", Game = ""; }

        public string Game = "";
        public string Host = "localhost", Slot = "", Password = "";
        public int Port = 38281;
        public int ItemsHandling = 7;              // others' items, our own, our starting inventory
        public string[] Tags = Array.Empty<string>();
        public bool WantSlotData;                  // ask for the slot's own data (SlotData), for a mod that has no patch file
        // asks where the server is now, before each try to connect (a hosted room that slept can wake at another port);
        // the port it had stands when the answer doesn't come. Null: the port never moves.
        public Func<Task<int>> FindPort;
        public string Uuid = Guid.NewGuid().ToString("N");
        public Action<string> Log = _ => { };

        readonly object gate = new object();
        public string State { get; private set; } = "off";    // off, connecting, connected, retrying, refused
        public string LastError { get; private set; } = "";
        public string Url { get; private set; } = "";
        public int MySlot { get; private set; } = -1;
        public int Team { get; private set; }
        public int Generation { get; private set; }              // counts Connected (the game re-syncs on each)
        public bool GoalSent { get; private set; }
        public JsonElement? SlotData { get; private set; }       // the slot's options as its world sent them (WantSlotData)
        public string SeedName { get; private set; } = "";       // the multiworld's (RoomInfo)
        public bool PasswordNeeded { get; private set; }

        readonly List<NetItem> received = new List<NetItem>();
        readonly HashSet<long> checkedLocations = new HashSet<long>(), missing = new HashSet<long>(), pending = new HashSet<long>();
        readonly Dictionary<long, NetItem> scouted = new Dictionary<long, NetItem>();
        readonly Dictionary<int, Player> players = new Dictionary<int, Player>();
        readonly Dictionary<string, Dictionary<long, string>> itemNames = new Dictionary<string, Dictionary<long, string>>();
        readonly Dictionary<string, Dictionary<long, string>> locationNames = new Dictionary<string, Dictionary<long, string>>();
        Dictionary<string, long> locationIds = new Dictionary<string, long>(), itemIds = new Dictionary<string, long>();
        readonly List<string> messages = new List<string>();
        bool goal;
        List<long> scoutWanted;

        ClientWebSocket ws;
        CancellationTokenSource cts;
        Task loop;
        readonly SemaphoreSlim sendLock = new SemaphoreSlim(1, 1);

        // --- the game's view (copies, under the lock) -----------------------------------------------

        public List<NetItem> Received { get { lock (gate) return received.ToList(); } }
        public int ReceivedCount { get { lock (gate) return received.Count; } }
        public HashSet<long> Checked { get { lock (gate) return new HashSet<long>(checkedLocations); } }
        public int MissingCount { get { lock (gate) return missing.Count; } }
        public List<long> Missing { get { lock (gate) return missing.ToList(); } }
        public List<long> Locations { get { lock (gate) return missing.Concat(checkedLocations).Distinct().ToList(); } }
        public int PendingCount { get { lock (gate) return pending.Count; } }
        public bool HasData { get { lock (gate) return locationIds.Count > 0; } }
        public long LocationId(string name) { lock (gate) return locationIds.TryGetValue(name, out var id) ? id : -1; }
        public long ItemId(string name) { lock (gate) return itemIds.TryGetValue(name, out var id) ? id : -1; }
        public string OurItemName(long id) => ItemName(Game, id);
        public string ItemName(string game, long id) { lock (gate) return game != null && itemNames.TryGetValue(game, out var d) && d.TryGetValue(id, out var n) ? n : $"item {id}"; }
        public string LocationName(string game, long id) { lock (gate) return game != null && locationNames.TryGetValue(game, out var d) && d.TryGetValue(id, out var n) ? n : $"location {id}"; }
        public Player PlayerOf(int slot) { lock (gate) return players.TryGetValue(slot, out var p) ? p : new Player { Slot = slot, Alias = slot == 0 ? "Archipelago" : $"player {slot}" }; }
        public NetItem Scouted(long location) { lock (gate) return scouted.TryGetValue(location, out var i) ? i : null; }
        public int ScoutedCount { get { lock (gate) return scouted.Count; } }
        public List<string> TakeMessages() { lock (gate) { var m = messages.ToList(); messages.Clear(); return m; } }
        public bool Running => loop != null && !loop.IsCompleted;

        // what another player's item is called (the game of the player it belongs to)
        public string NameFor(NetItem i) => ItemName(PlayerOf(i.Player).Game, i.Item);

        // --- control ---------------------------------------------------------------------------------

        public void Start()
        {
            Stop();
            cts = new CancellationTokenSource();
            var token = cts.Token;
            lock (gate) { State = "connecting"; LastError = ""; }
            loop = Task.Run(() => Run(token));
        }

        public void Stop()
        {
            try { cts?.Cancel(); } catch (Exception) { }
            try { ws?.Abort(); } catch (Exception) { }
            try { loop?.Wait(3000); } catch (Exception) { }
            loop = null;
            lock (gate) { if (State != "refused") State = "off"; }
        }

        public void Check(IEnumerable<long> ids)
        {
            List<long> fresh;
            lock (gate)
            {
                fresh = ids.Where(i => i >= 0 && !checkedLocations.Contains(i) && pending.Add(i)).ToList();
            }
            if (fresh.Count > 0) _ = SendAsync(new Dictionary<string, object> { ["cmd"] = "LocationChecks", ["locations"] = fresh });
        }

        public void Goal()
        {
            lock (gate) goal = true;
            _ = SendGoal();
        }

        public void Scout(IEnumerable<long> ids)
        {
            var list = ids.Where(i => i >= 0).Distinct().ToList();
            lock (gate) scoutWanted = list;
            if (list.Count > 0) _ = SendAsync(new Dictionary<string, object> { ["cmd"] = "LocationScouts", ["locations"] = list, ["create_as_hint"] = 0 });
        }

        public void Say(string text) => _ = SendAsync(new Dictionary<string, object> { ["cmd"] = "Say", ["text"] = text });

        async Task SendGoal()
        {
            if (await SendAsync(new Dictionary<string, object> { ["cmd"] = "StatusUpdate", ["status"] = 30 }))
                lock (gate) GoalSent = State == "connected";
        }

        // --- the connection --------------------------------------------------------------------------

        public static List<string> Urls(string host, int port)
        {
            host = (host ?? "").Trim();
            if (host.Contains("://")) return new List<string> { HasPort(host) ? host : host.TrimEnd('/') + ":" + port };
            int colon = host.LastIndexOf(':');
            if (colon > 0 && int.TryParse(host.Substring(colon + 1), out int p)) { port = p; host = host.Substring(0, colon); }
            bool local = host == "localhost" || host.StartsWith("127.") || host == "::1" || host.StartsWith("192.168.") || host.StartsWith("10.");
            var ws = $"ws://{host}:{port}";
            var wss = $"wss://{host}:{port}";
            return local ? new List<string> { ws, wss } : new List<string> { wss, ws };
        }

        static bool HasPort(string url)
        {
            var rest = url.Substring(url.IndexOf("://", StringComparison.Ordinal) + 3);
            return rest.Contains(':');
        }

        async Task Run(CancellationToken token)
        {
            int wait = 5;
            while (!token.IsCancellationRequested)
            {
                bool refused = false;
                if (FindPort != null)
                    try { Port = await FindPort(); }
                    catch (Exception e) { Log($"[ap] the room's port: {e.Message}"); }
                foreach (var url in Urls(Host, Port))
                {
                    if (token.IsCancellationRequested) break;
                    try
                    {
                        lock (gate) { State = "connecting"; Url = url; }
                        using var sock = new ClientWebSocket();
                        sock.Options.KeepAliveInterval = TimeSpan.FromSeconds(20);
                        ws = sock;
                        using (var timeout = CancellationTokenSource.CreateLinkedTokenSource(token))
                        {
                            timeout.CancelAfter(TimeSpan.FromSeconds(10));
                            await sock.ConnectAsync(new Uri(url), timeout.Token);
                        }
                        Log($"[ap] connected to {url}");
                        wait = 5;
                        await Receive(sock, token);
                        lock (gate) refused = State == "refused";
                        if (refused) break;
                        break;   // a dropped connection: retry this url scheme first next time
                    }
                    catch (Exception e) when (!token.IsCancellationRequested)
                    {
                        lock (gate) LastError = e.InnerException?.Message ?? e.Message;
                        Log($"[ap] {url}: {LastError}");
                    }
                    finally { ws = null; }
                }
                lock (gate) refused = State == "refused";
                if (refused || token.IsCancellationRequested) break;
                lock (gate) State = "retrying";
                try { await Task.Delay(TimeSpan.FromSeconds(wait), token); } catch (TaskCanceledException) { break; }
                wait = Math.Min(30, wait * 2);
            }
        }

        async Task Receive(ClientWebSocket sock, CancellationToken token)
        {
            var buffer = new byte[1 << 16];
            var text = new System.IO.MemoryStream();
            while (sock.State == WebSocketState.Open && !token.IsCancellationRequested)
            {
                var r = await sock.ReceiveAsync(new ArraySegment<byte>(buffer), token);
                if (r.MessageType == WebSocketMessageType.Close)
                {
                    lock (gate) LastError = $"closed by the server ({r.CloseStatusDescription})";
                    break;
                }
                text.Write(buffer, 0, r.Count);
                if (!r.EndOfMessage) continue;
                var json = Encoding.UTF8.GetString(text.GetBuffer(), 0, (int)text.Length);
                text.SetLength(0);
                try { await Handle(json); }
                catch (Exception e) { Log($"[ap] bad message: {e.Message}"); }
            }
        }

        async Task<bool> SendAsync(params Dictionary<string, object>[] cmds)
        {
            var sock = ws;
            if (sock == null || sock.State != WebSocketState.Open) return false;
            var bytes = JsonSerializer.SerializeToUtf8Bytes(cmds);
            await sendLock.WaitAsync();
            try
            {
                await sock.SendAsync(new ArraySegment<byte>(bytes), WebSocketMessageType.Text, true, CancellationToken.None);
                return true;
            }
            catch (Exception e) { Log($"[ap] send failed: {e.Message}"); return false; }
            finally { sendLock.Release(); }
        }

        // --- the protocol ----------------------------------------------------------------------------

        public async Task Handle(string json)
        {
            using var doc = JsonDocument.Parse(json);
            foreach (var m in doc.RootElement.EnumerateArray())
            {
                var cmd = m.GetProperty("cmd").GetString();
                switch (cmd)
                {
                    case "RoomInfo":
                        {
                            var games = m.TryGetProperty("games", out var g) ? g.EnumerateArray().Select(x => x.GetString()).ToList() : new List<string>();
                            if (!games.Contains(Game)) games.Add(Game);
                            lock (gate)
                            {
                                SeedName = m.TryGetProperty("seed_name", out var sn) && sn.ValueKind == JsonValueKind.String ? sn.GetString() : "";
                                PasswordNeeded = m.TryGetProperty("password", out var pw) && pw.ValueKind == JsonValueKind.True;
                            }
                            await SendAsync(new Dictionary<string, object> { ["cmd"] = "GetDataPackage", ["games"] = games });
                            break;
                        }
                    case "DataPackage":
                        {
                            lock (gate)
                            {
                                foreach (var gp in m.GetProperty("data").GetProperty("games").EnumerateObject())
                                {
                                    var items = new Dictionary<long, string>();
                                    var locs = new Dictionary<long, string>();
                                    foreach (var kv in gp.Value.GetProperty("item_name_to_id").EnumerateObject()) items[kv.Value.GetInt64()] = kv.Name;
                                    foreach (var kv in gp.Value.GetProperty("location_name_to_id").EnumerateObject()) locs[kv.Value.GetInt64()] = kv.Name;
                                    itemNames[gp.Name] = items;
                                    locationNames[gp.Name] = locs;
                                    if (gp.Name == Game)
                                    {
                                        itemIds = items.ToDictionary(kv => kv.Value, kv => kv.Key);
                                        locationIds = locs.GroupBy(kv => kv.Value).ToDictionary(x => x.Key, x => x.First().Key);
                                    }
                                }
                            }
                            await SendAsync(new Dictionary<string, object>
                            {
                                ["cmd"] = "Connect", ["password"] = Password ?? "", ["game"] = Game, ["name"] = Slot, ["uuid"] = Uuid,
                                ["version"] = new Dictionary<string, object> { ["major"] = 0, ["minor"] = 6, ["build"] = 3, ["class"] = "Version" },
                                ["items_handling"] = ItemsHandling, ["tags"] = Tags, ["slot_data"] = WantSlotData,
                            });
                            break;
                        }
                    case "Connected":
                        {
                            List<long> resend;
                            bool sendGoal;
                            lock (gate)
                            {
                                LastError = "";
                                MySlot = m.GetProperty("slot").GetInt32();
                                Team = m.GetProperty("team").GetInt32();
                                Players(m);
                                if (m.TryGetProperty("slot_data", out var sd) && sd.ValueKind == JsonValueKind.Object) SlotData = sd.Clone();
                                if (m.TryGetProperty("slot_info", out var si))
                                    foreach (var kv in si.EnumerateObject())
                                        if (int.TryParse(kv.Name, out int s))
                                        {
                                            var p = PlayerOrNew(s);
                                            p.Game = kv.Value.GetProperty("game").GetString();
                                            if (p.Name == "") p.Name = kv.Value.GetProperty("name").GetString();
                                            if (p.Alias == "") p.Alias = p.Name;
                                        }
                                checkedLocations.Clear();
                                foreach (var x in m.GetProperty("checked_locations").EnumerateArray()) checkedLocations.Add(x.GetInt64());
                                missing.Clear();
                                foreach (var x in m.GetProperty("missing_locations").EnumerateArray()) missing.Add(x.GetInt64());
                                pending.ExceptWith(checkedLocations);
                                resend = pending.ToList();
                                sendGoal = goal;
                                Generation++;
                                State = "connected";      // last: whoever reads the state without the lock finds the rest filled in
                            }
                            Log($"[ap] slot {Slot} (#{MySlot}) connected: {CheckedCount()} locations checked, {MissingCount} to go");
                            if (resend.Count > 0) await SendAsync(new Dictionary<string, object> { ["cmd"] = "LocationChecks", ["locations"] = resend });
                            List<long> sc;
                            lock (gate) sc = scoutWanted;
                            if (sc != null && sc.Count > 0) await SendAsync(new Dictionary<string, object> { ["cmd"] = "LocationScouts", ["locations"] = sc, ["create_as_hint"] = 0 });
                            if (sendGoal) await SendGoal();
                            break;
                        }
                    case "ConnectionRefused":
                        {
                            var errors = m.TryGetProperty("errors", out var e) ? string.Join(", ", e.EnumerateArray().Select(x => x.GetString())) : "refused";
                            lock (gate) { State = "refused"; LastError = errors; }
                            Log($"[ap] connection refused: {errors}");
                            try { await ws.CloseAsync(WebSocketCloseStatus.NormalClosure, "refused", CancellationToken.None); } catch (Exception) { }
                            break;
                        }
                    case "ReceivedItems":
                        {
                            int index = m.GetProperty("index").GetInt32();
                            var items = m.GetProperty("items").EnumerateArray().Select(ReadItem).ToList();
                            bool sync = false;
                            lock (gate)
                            {
                                if (index == 0) { received.Clear(); received.AddRange(items); }
                                else if (index == received.Count) received.AddRange(items);
                                else if (index < received.Count)
                                {
                                    // overlapping resend: keep what we have, add the rest
                                    for (int i = received.Count - index; i < items.Count; i++) received.Add(items[i]);
                                }
                                else sync = true;
                            }
                            if (sync) await SendAsync(new Dictionary<string, object> { ["cmd"] = "Sync" });
                            break;
                        }
                    case "RoomUpdate":
                        lock (gate)
                        {
                            if (m.TryGetProperty("checked_locations", out var cl))
                                foreach (var x in cl.EnumerateArray()) { checkedLocations.Add(x.GetInt64()); missing.Remove(x.GetInt64()); pending.Remove(x.GetInt64()); }
                            Players(m);
                        }
                        break;
                    case "LocationInfo":
                        lock (gate)
                            foreach (var x in m.GetProperty("locations").EnumerateArray())
                            {
                                var i = ReadItem(x);
                                scouted[i.Location] = i;
                            }
                        break;
                    case "PrintJSON":
                        {
                            var line = PrintText(m);
                            if (line.Length > 0)
                                lock (gate)
                                {
                                    messages.Add(line);
                                    if (messages.Count > 50) messages.RemoveAt(0);
                                }
                            Log("[ap] " + line);
                            break;
                        }
                }
            }
        }

        int CheckedCount() { lock (gate) return checkedLocations.Count; }

        Player PlayerOrNew(int slot)
        {
            if (!players.TryGetValue(slot, out var p)) players[slot] = p = new Player { Slot = slot };
            return p;
        }

        void Players(JsonElement m)
        {
            if (!m.TryGetProperty("players", out var ps)) return;
            foreach (var x in ps.EnumerateArray())
            {
                int slot = x.GetProperty("slot").GetInt32();
                var p = PlayerOrNew(slot);
                p.Team = x.GetProperty("team").GetInt32();
                p.Alias = x.TryGetProperty("alias", out var a) ? a.GetString() : p.Alias;
                p.Name = x.TryGetProperty("name", out var n) ? n.GetString() : p.Name;
            }
        }

        static NetItem ReadItem(JsonElement x) => new NetItem
        {
            Item = x.GetProperty("item").GetInt64(),
            Location = x.GetProperty("location").GetInt64(),
            Player = x.GetProperty("player").GetInt32(),
            Flags = x.TryGetProperty("flags", out var f) ? f.GetInt32() : 0,
        };

        // a PrintJSON's parts as plain text (player, item and location ids named)
        string PrintText(JsonElement m)
        {
            if (!m.TryGetProperty("data", out var data)) return "";
            var sb = new StringBuilder();
            foreach (var part in data.EnumerateArray())
            {
                var text = part.TryGetProperty("text", out var t) ? t.GetString() ?? "" : "";
                var type = part.TryGetProperty("type", out var ty) ? ty.GetString() : "text";
                int owner = part.TryGetProperty("player", out var pl) && pl.ValueKind == JsonValueKind.Number ? pl.GetInt32() : MySlot;
                switch (type)
                {
                    case "player_id": sb.Append(int.TryParse(text, out int s) ? PlayerOf(s).Alias : text); break;
                    case "item_id": sb.Append(long.TryParse(text, out long i) ? ItemName(PlayerOf(owner).Game, i) : text); break;
                    case "location_id": sb.Append(long.TryParse(text, out long l) ? LocationName(PlayerOf(owner).Game, l) : text); break;
                    default: sb.Append(text); break;
                }
            }
            return sb.ToString();
        }

        // --- what the game does with an item it received ----------------------------------------------

        // Our own item, found at one of our own checks: the game gave it there, so its echo from the server gives nothing
        // again. Starting inventory and !getitem (location < 0) and other players' items are given.
        public static bool FoundHere(NetItem i, int mySlot) => i.Player == mySlot && i.Location >= 0;
    }
}
