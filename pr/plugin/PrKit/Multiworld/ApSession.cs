using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;

namespace PrKit.Multiworld
{
    // A seed's life in a multiworld room, the parts that are the same in any mod (game-free: a mod's subclass says what
    // its game knows). The mod calls Update each frame and Checked/Goal when they happen:
    //  connecting  Connect (the player, or once by itself when a game of the seed is loaded); the client retries a lost
    //              connection until Disconnect; another seed made active ends it.
    //  checks      Checked(key) keeps the check in a file beside the seed (PendingFile) before it is sent, so one made
    //              offline, or in a game closed before it reached the server, goes out at the next connection. Once
    //              connected and playing, everything the loaded save has done (DoneInSave) is sent as well: a check from
    //              a save whose file was lost, or made while the file could not be written.
    //  items       the server's list is applied in order, and the save keeps how many (Applied): a save loaded from
    //              before some came gets those again. They wait until the game can take them (CanReceive, for half a
    //              second on end), a few a frame.
    //  goal        sent at once, kept in the same file, and sent again at each connection.
    // A key is the mod's own name for a location; LocationId turns it into the server's number (-1: not known yet).
    public abstract class ApSession
    {
        public const int ItemsPerFrame = 4;
        public const double SettleSeconds = 0.5;
        const string GoalKey = "(goal)";       // in the checks file: no location's name, so LocationId answers -1

        // --- the mod's side ----------------------------------------------------------------------------------------

        protected abstract string Seed { get; }                   // the active multiworld seed's id, null without one
        protected abstract string SlotName { get; }               // "" while unknown: nothing connects by itself
        protected abstract ApClient NewClient();                  // where to connect, as whom (not started)
        protected abstract string PendingFile { get; }            // null: nowhere to keep it
        protected abstract bool Playing { get; }                  // a game of the active seed is loaded
        protected abstract bool CanReceive { get; }               // ... and nothing is open, talking or fighting
        protected abstract int Applied { get; set; }              // items given so far, kept in the save
        protected abstract long LocationId(ApClient c, string key);
        protected abstract string Give(ApClient c, ApClient.NetItem i);   // gives it; the line to show, null: nothing given
        protected abstract void Show(string text);
        protected abstract void Log(string line);
        protected virtual void Warn(string what, Exception e) => Log($"[ap] {what}: {e.Message}");
        protected virtual IEnumerable<string> DoneInSave() => Array.Empty<string>();
        protected virtual IEnumerable<string> ToScout() => Array.Empty<string>();
        protected virtual void Connected(ApClient c) { }
        protected virtual string NameOf(string key) => key;       // a location as the player knows it

        // --- its state ---------------------------------------------------------------------------------------------

        public bool AutoConnect = true;
        public ApClient Client { get; private set; }
        public bool Wanted { get; private set; }                  // the player (or AutoConnect) asked to be connected
        public string LastReceived { get; private set; } = "";
        public string LastSent { get; private set; } = "";
        public string LastMessage { get; private set; } = "";
        public int AppliedThisRun { get; private set; }
        public bool GoalDone => goalSeed != null && goalSeed == Seed;
        public IReadOnlyCollection<string> Pending => pending.Where(k => k != GoalKey).ToList();

        readonly SortedSet<string> pending = new SortedSet<string>(StringComparer.Ordinal);
        string clientSeed, autoSeed, goalSeed, pendingFor;
        int seenGeneration;
        bool readSave;
        double freeSince = -1;

        // --- connecting --------------------------------------------------------------------------------------------

        public bool Connect()
        {
            if (Seed == null) return false;
            Wanted = true;
            autoSeed = Seed;          // once per seed by itself: Disconnect stays disconnected
            Client?.Stop();
            Client = NewClient();
            clientSeed = Seed;
            seenGeneration = 0;
            readSave = false;
            LoadPending();
            Client.Start();
            return true;
        }

        public void Disconnect()
        {
            Wanted = false;
            Client?.Stop();
            Client = null;
            clientSeed = null;
        }

        // the same in a few words, for a row's value (Status is too long for one while connected)
        public string Brief() => Client switch
        {
            { State: "connected" } c => "connected as " + c.Slot,
            { State: "refused" } => "refused",
            { State: "retrying" } => "reconnecting",
            _ => Status(),
        };

        // one line on the connection, for a screen
        public string Status()
        {
            var c = Client;
            if (c == null) return Wanted ? "starting" : "not connected";
            switch (c.State)
            {
                case "connected":
                    return $"connected as {c.Slot} ({c.Url.Replace("ws://", "").Replace("wss://", "")}): " +
                           $"{c.Checked.Count} sent, {c.MissingCount} to go, {c.ReceivedCount} items received" +
                           (c.PendingCount > 0 ? $", {c.PendingCount} waiting" : "");
                case "refused": return "refused: " + c.LastError;
                case "retrying": return "reconnecting" + (c.LastError != "" ? $" ({c.LastError})" : "");
                default: return c.State;
            }
        }

        // --- each frame --------------------------------------------------------------------------------------------

        // now: seconds on any clock that only goes forward
        public void Update(double now)
        {
            if (Seed == null)
            {
                if (Client != null) Disconnect();
                return;
            }
            if (Client != null && clientSeed != Seed) Disconnect();
            if (Client == null && AutoConnect && autoSeed != Seed && SlotName != "" && Playing) Connect();
            var c = Client;
            if (c == null) return;
            foreach (var m in c.TakeMessages()) LastMessage = m;
            if (c.State != "connected") return;
            if (seenGeneration != c.Generation)
            {
                seenGeneration = c.Generation;
                OnConnected(c);
            }
            if (!Playing) { freeSince = -1; return; }
            if (!readSave && Applied >= c.ReceivedCount) return;      // nothing to do: the game isn't asked
            if (!Free(now)) return;
            if (readSave)
            {
                c.Check(DoneInSave().Select(k => LocationId(c, k)));
                readSave = false;
            }
            Receive(c);
        }

        bool Free(double now)
        {
            if (!CanReceive) { freeSince = -1; return false; }
            if (freeSince < 0) freeSince = now;
            return now - freeSince >= SettleSeconds;
        }

        void OnConnected(ApClient c)
        {
            var ids = Pending.Select(k => LocationId(c, k)).Where(i => i >= 0).ToList();
            c.Check(ids);
            readSave = true;          // (in the field: at the title the previous game's flags can still be in memory)
            c.Scout(ToScout().Select(k => LocationId(c, k)));
            if (GoalDone) c.Goal();
            Log($"[ap] connected: {ids.Count} checks resent, {c.ReceivedCount} items on the server for us");
            Connected(c);
        }

        void Receive(ApClient c)
        {
            int applied = Applied;
            var items = c.Received;
            if (applied >= items.Count) return;
            var given = new List<string>();
            for (int k = 0; k < ItemsPerFrame && applied < items.Count; k++, applied++)
            {
                string line = null;
                // (an item the game can't take must not stop the ones after it)
                try { line = Give(c, items[applied]); }
                catch (Exception e) { Warn("item " + items[applied].Item, e); }
                if (line != null) given.Add(line);
                AppliedThisRun++;
            }
            Applied = applied;
            if (given.Count == 0) return;
            LastReceived = given[given.Count - 1];
            Show(string.Join("\n", given.Take(3)) + (given.Count > 3 ? $"\n...and {given.Count - 3} more" : ""));
        }

        // --- checks and the goal -----------------------------------------------------------------------------------

        public void Checked(string key)
        {
            if (Seed == null || string.IsNullOrEmpty(key)) return;
            if (pendingFor != Seed) LoadPending();
            if (pending.Add(key)) SavePending();
            LastSent = NameOf(key);
            var c = Client;
            long id = c == null ? -1 : LocationId(c, key);
            if (id >= 0) c.Check(new[] { id });
            Log($"[ap] checked {LastSent} (id {id}){(c?.State == "connected" ? "" : ": sent when connected")}");
        }

        public void Goal()
        {
            if (Seed == null) return;
            if (pendingFor != Seed) LoadPending();
            goalSeed = Seed;
            if (pending.Add(GoalKey)) SavePending();
            Client?.Goal();
        }

        void LoadPending()
        {
            pending.Clear();
            pendingFor = Seed;
            try
            {
                var p = PendingFile;
                if (p != null && File.Exists(p)) pending.UnionWith(JsonSerializer.Deserialize<List<string>>(File.ReadAllText(p)));
                if (pending.Contains(GoalKey)) goalSeed = Seed;
            }
            catch (Exception e) { Warn("checks file unread", e); }
        }

        void SavePending()
        {
            try
            {
                var p = PendingFile;
                if (p == null) return;
                File.WriteAllText(p + ".tmp", JsonSerializer.Serialize(pending.ToList()));
                if (File.Exists(p)) File.Replace(p + ".tmp", p, null); else File.Move(p + ".tmp", p);
            }
            catch (Exception e) { Warn("checks file unwritten", e); }
        }

        // someone else's item (or ours) at one of our locations, as the room says: "Bob's Hookshot", "your Potion"; null
        // while it isn't known
        public string At(long location)
        {
            var c = Client;
            var item = c == null || location < 0 ? null : c.Scouted(location);
            if (item == null) return null;
            return item.Player == c.MySlot ? $"your {c.NameFor(item)}" : $"{c.PlayerOf(item.Player).Alias}'s {c.NameFor(item)}";
        }

        public string Report() =>
            $"status {Status()}, applied {Applied}, this run {AppliedThisRun}, pending {Pending.Count}, " +
            $"last sent '{LastSent}', last received '{LastReceived}', goal {GoalDone}, sent {Client?.GoalSent}";
    }
}
