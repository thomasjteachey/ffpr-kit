#if PRKIT_PORTS   // the SNES port hosts' parts (FF IV-VI builds: PrKit.props)
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using Last.Management;

namespace PrKit.Events
{
    // A port's Track pages (a randomizer's tracker in the field menu: a mod shows them, e.g. FieldMenuEntry +
    // SeedScreen.ShowPages): read from track.json beside the port's event package (the porter's write_track), shown as
    // the game is now.
    //  Progress   counts: checks taken and in reach, key items, jobs
    //  In Reach   the checks left that the mod's rules say can be had now
    //  Key Items  each key item (dim once owned) and the places whose locks it opens
    //  Worlds     each world map, "here" on it, open or what opens it, the key items that bring its vehicles
    //  Checks     each reward place by its neutral name: in reach or what it needs, and what the seed put there only once
    //             it is taken (dim then)
    //  Hints      what the people who tell where rewards are have told the player so far (a seed with hints only)
    // The data and the rules are PortChecks' (Name, Taken, WayTo, MayShowReward). This class reads the file, asks the game, and
    // keeps the game's record beside its saves: the reward slots the event VM gave and the hints it showed
    // (SnesEventRunner.Run hands it Give and Hear), or that the game's own people and scripts did.
    public static class PortTrack
    {
        public const string File = "track.json";

        public sealed class Page { public string Title; public Func<List<TrackRow>> Rows; }

        public static PortChecks Data { get; private set; } = new PortChecks();
        public static List<PortChecks.KeyItem> KeyItems => Data.KeyItems;
        public static List<PortChecks.Check> Checks => Data.Checks;
        public static List<PortChecks.World> Worlds => Data.Worlds;
        public static string State { get; private set; } = "not read";
        static (string Path, DateTime Written, long Size) readFrom;
        static TrackRecord record = new TrackRecord();

        // a check was just taken (a stream tracker's or a multiworld's cue)
        public static event Action<PortChecks.Check> CheckTaken;
        // a hint was just heard for the first time in this game
        public static event Action<PortChecks.Hint> HintHeard;

        // track.json from the hosted port's folder (again when the port changed: another seed is written to the same file)
        public static bool Load()
        {
            var dir = SnesEventHost.Folder;
            if (dir == null) { State = "no port hosted"; return false; }
            var file = new FileInfo(Path.Combine(dir, File));
            var now = file.Exists ? (file.FullName, file.LastWriteTimeUtc, file.Length) : (file.FullName, default, -1);
            if (readFrom == now) return KeyItems.Count + Checks.Count > 0;
            readFrom = now;
            Data = new PortChecks();
            if (!file.Exists) State = "no " + File + " in " + dir;
            else
                try
                {
                    Data = PortChecks.Parse(System.IO.File.ReadAllText(file.FullName));
                    State = $"{KeyItems.Count} key items, {Checks.Count} checks, {Worlds.Count} worlds";
                }
                catch (Exception e) { State = "unreadable: " + e.Message; }
            Data.Record = record;
            Data.Bit = b => SnesEventRunner.State?.Bit(b) ?? false;
            Data.Flag = Opened;
            Data.Holds = HeldNow;
            Data.TextOf = Text;
            return KeyItems.Count + Checks.Count > 0;
        }

        // SnesEventHost, as it takes a port on: the record goes with each save of a port that has Track data, and the
        // remaster's own words are listened to (below)
        public static void Persist(HarmonyLib.Harmony h)
        {
            SaveSidecars.Add(h, "track", () => Load() ? record.Serialize() : null, text => Keep(TrackRecord.Parse(text)),
                             () => Keep(new TrackRecord { Whole = true }));
            Hooks.Patch(h, typeof(Last.Map.EventProcedure), "EventTalk", typeof(PortTrack), prefix: nameof(Talk_Prefix));
            Hooks.Patch(h, typeof(Last.Interpreter.Instructions.Message), "Msg", typeof(PortTrack), prefix: nameof(Msg_Prefix));
        }

        static void Keep(TrackRecord r) { record = r; Data.Record = r; lastKey = null; }

        // the event VM ran the mod's reward command for this slot (at: where in the event code)
        public static void Give(int slot, int at)
        {
            Load();
            if (Data.Give(slot, at) is { } c)
                try { CheckTaken?.Invoke(c); }
                catch (Exception e) { Hooks.WarnOnce("track-check-taken", e); }
        }

        // the event VM shows this dialogue line
        public static void Hear(int line)
        {
            Load();
            Tell(Data.Hear(line));
        }

        static void Tell(PortChecks.Hint h)
        {
            if (h != null)
                try { HintHeard?.Invoke(h); }
                catch (Exception e) { Hooks.WarnOnce("track-hint-heard", e); }
        }

        // The remaster's own words: a room the mod left alone keeps its people and scripts, and the port puts the mod's
        // lines on their messages. EventTalk: somebody with a message and no script (their map object's message_key).
        // Msg: a script's line, asked again each frame until it is read (lastKey: looked up once).
        static string lastKey;

        static void Hear(string key)
        {
            if (string.IsNullOrEmpty(key) || key == lastKey) return;
            lastKey = key;
            Load();
            Tell(Data.Hear(key));
        }

        public static void Talk_Prefix(string __0)
        {
            try { Hear(__0); }
            catch (Exception e) { Hooks.WarnOnce("track-talk", e); }
        }

        public static void Msg_Prefix(Last.Interpreter.Core __0)
        {
            try { if (__0?.op?.sValues is { Length: > 0 } words) Hear(words[0]); }
            catch (Exception e) { Hooks.WarnOnce("track-msg", e); }
        }

        // --- the game as it is now ---------------------------------------------------------------------------

        // a system-text key in the game's language, else the porter's English
        public static string Text(string key, string fallback)
        {
            if (!string.IsNullOrEmpty(key))
                try
                {
                    var s = MessageManager.Instance?.GetMessage(key, false);
                    if (!string.IsNullOrEmpty(s) && s != key) return System.Text.RegularExpressions.Regex.Replace(s, "<[^>]*>", "").Trim();
                }
                catch (Exception) { }
            return fallback ?? "";
        }

        static bool Opened(int flag)
        {
            try { return Last.Map.MapUIManager.GetTreasureFlag(flag); }
            catch (Exception) { return false; }
        }

        // the party has the content, whatever its kind: an item held or worn, a spell or ability known (PartyContent)
        public static bool Owned(int content) => content >= 0 && PartyContent.Has(content);

        // Owned, asked of the game four times a second at most: the pages' rows are read every frame, and each check asks
        // for the key items it takes
        static readonly Dictionary<int, bool> held = new Dictionary<int, bool>();
        static long heldUntil;
        static bool HeldNow(int content)
        {
            long now = Environment.TickCount64;
            if (now >= heldUntil) { held.Clear(); heldUntil = now + 250; }
            return held.TryGetValue(content, out bool has) ? has : held[content] = Owned(content);
        }

        static int CurrentMap()
        {
            try { return UserDataManager.Instance()?.CurrentMapId ?? -1; }
            catch (Exception) { return -1; }
        }

        // --- the pages ------------------------------------------------------------------------------------------

        static TrackRow Line(string label, string value, bool dim, string help = "") =>
            new TrackRow { Label = label, Value = value ?? "", Dim = dim, Help = help };

        public static List<TrackRow> ProgressRows()
        {
            var rows = new List<TrackRow>();
            int taken = Checks.Count(c => Data.Taken(c) == true), untold = Checks.Count(c => Data.Taken(c) == null);
            rows.Add(Line("Checks taken", $"{taken} / {Checks.Count}", false, untold == 0 ? "" :
                         $"{untold} more may be taken: this save is older than Track's record of them."));
            var ways = Checks.Where(c => Data.Taken(c) != true).Select(c => Data.WayTo(c).Reach).ToList();
            rows.Add(Line("Checks in reach now", ways.Count(w => w == Reach.Open).ToString(), false,
                         $"{ways.Count(w => w == Reach.Blocked)} need something more, and for {ways.Count(w => w == Reach.Unknown)} the seed's rules don't tell."));
            rows.Add(Line("Key items", $"{KeyItems.Count(Data.Has)} / {KeyItems.Count}", false));
            int jobs = 0;
            try { jobs = UserDataManager.Instance()?.ReleasedJobs?.Count ?? 0; } catch (Exception) { }
            rows.Add(Line("Jobs released", jobs.ToString(), false));
            int locks = KeyItems.Sum(k => k.Locks.Count), open = KeyItems.Where(Data.Has).Sum(k => k.Locks.Count);
            rows.Add(Line("Locks opened", $"{open} / {locks}", false));
            return rows;
        }

        public static List<TrackRow> KeyItemRows()
        {
            var rows = new List<TrackRow>();
            foreach (var k in KeyItems)
            {
                bool owned = Data.Has(k);
                var locks = string.Join(", ", k.Locks.Select(l => Text(l.Key, l.Text)).Where(s => s != "").Distinct());
                rows.Add(Line(Text(k.Key, k.Text), owned ? "owned" + (locks != "" ? ": " + locks : "") : locks, owned,
                             locks != "" ? "Opens: " + locks : "Opens no lock on its own."));
            }
            return rows;
        }

        public static List<TrackRow> WorldRows()
        {
            var rows = new List<TrackRow>();
            int here = CurrentMap();
            foreach (var w in Worlds)
            {
                var say = new List<string>();
                if (w.PrMap >= 0 && w.PrMap == here) say.Add("you are here");
                if (!Data.IsOpen(w)) say.Add("shut");
                if (w.KeyItems.Count > 0) say.Add("vehicles: " + string.Join(", ", w.KeyItems));
                rows.Add(Line(w.Name, string.Join("; ", say), !Data.IsOpen(w), Data.IsOpen(w) ? "" : Data.WorldHelp(w)));
            }
            return rows;
        }

        // Progress, In Reach, Key Items, Worlds, Checks, and Hints when the seed has any; a mod adds its own (its seed) after
        public static List<Page> Pages()
        {
            Load();
            var pages = new List<Page>
            {
                new Page { Title = "Progress", Rows = ProgressRows },
                new Page { Title = "In Reach", Rows = () => Data.ReachRows() },
                new Page { Title = "Key Items", Rows = KeyItemRows },
                new Page { Title = "Worlds", Rows = WorldRows },
                new Page { Title = "Checks", Rows = () => Data.CheckRows() },
            };
            if (Data.Hints.Count > 0) pages.Add(new Page { Title = "Hints", Rows = () => Data.HintRows() });
            return pages;
        }
    }
}
#endif
