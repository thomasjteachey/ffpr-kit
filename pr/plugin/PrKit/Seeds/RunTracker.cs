using System;
using System.Collections.Generic;
using System.IO;
using System.Text.Json;
using BepInEx.Configuration;
using Time = UnityEngine.Time;

namespace PrKit.Seeds
{
    // The autotracker: the run's state as JSON, so community trackers and OBS overlays update themselves. tracker.json in
    // the mod's data folder (written whole to a .tmp then moved over, only when it changed, at most once a second) and,
    // with [Tracker] Server on, http://127.0.0.1:<Port>/tracker.json plus an overlay page at / (TrackerServer). The kit
    // says the seed, the time and the race; the mod adds what it tracks (Fill).
    public sealed class RunTracker
    {
        public string Mod = "Seed run", Version = "";
        public RunTimer Timer;                              // its seed, clock, Tag, On and Testing
        public Func<string> Dir = () => null;
        public string FileSetting = "Write the run's state to tracker.json once a second when it changes, for autotrackers.";
        public Action<Dictionary<string, object>, SeedInfo> Fill = (_, _) => { };   // in a game with a seed
        public string Overlay { get => server.Overlay; set => server.Overlay = value; }

        ConfigEntry<bool> fileEntry, serverEntry;
        ConfigEntry<int> portEntry;
        readonly TrackerServer server = new TrackerServer();
        string last = "";
        float next;
        public int Writes;           // tests
        public bool TestServer;      // tests: a server on a free port, the file as tracker-test.json

        const string FileName = "tracker.json", TestFileName = "tracker-test.json";
        public string FilePath => Path.Combine(Dir(), Timer.Testing() ? TestFileName : FileName);
        public int ServerPort => server.Port;
        public string ServerStatus => server.Status;
        public string Json => last;

        public void Init(ConfigFile cfg)
        {
            fileEntry = cfg.Bind("Tracker", "File", true, FileSetting);
            serverEntry = cfg.Bind("Tracker", "Server", false,
                "Serve the same JSON at http://127.0.0.1:<Port>/tracker.json (CORS open) and an overlay page at http://127.0.0.1:<Port>/ for OBS browser sources. This computer only.");
            portEntry = cfg.Bind("Tracker", "Port", 16840, "The tracker server's port.");
            server.Tag = Timer.Tag;
            server.Log = Kit.Info;
        }

        public bool FileOn => fileEntry?.Value ?? false;
        public bool ServerOn => serverEntry?.Value ?? false;
        public int Port => portEntry?.Value ?? 16840;
        public void ToggleFile() { if (fileEntry != null) fileEntry.Value = !fileEntry.Value; }
        public void ToggleServer() { if (serverEntry != null) serverEntry.Value = !serverEntry.Value; }

        public void Update(bool onTitle)
        {
            if (!Timer.On()) return;
            float now = Time.unscaledTime;
            if (now < next) return;
            next = now + 1;
            bool test = Timer.Testing();
            bool serve = test ? TestServer : ServerOn;
            if (serve && server.Port == 0) server.Start(test ? 0 : Port);
            else if (!serve && server.Port != 0) server.Stop();
            if (!(test ? TestServer : FileOn) && !serve) return;
            string json;
            try { json = Build(onTitle); }
            catch (Exception e) { Hooks.WarnOnce("tracker-build", e); return; }
            if (json == last) return;
            last = json;
            server.Json = json;
            if (!(test ? TestServer : FileOn)) return;
            try
            {
                var path = FilePath;
                var tmp = path + ".tmp";
                File.WriteAllText(tmp, json);
                if (File.Exists(path)) File.Replace(tmp, path, null); else File.Move(tmp, path);
                Writes++;
            }
            catch (Exception e) { Hooks.WarnOnce("tracker-write", e); }
        }

        public void TestStop()
        {
            TestServer = false;
            server.Stop();
            try { var path = Path.Combine(Dir(), TestFileName); if (File.Exists(path)) File.Delete(path); } catch (Exception) { }
        }

        string Build(bool onTitle)
        {
            var s = Timer.Seed();
            var c = Timer.Clock;
            var root = new Dictionary<string, object>
            {
                ["mod"] = Mod,
                ["version"] = Version,
                ["onTitle"] = onTitle,
                ["seed"] = s?.SeedText ?? "",
                ["hash"] = s?.Hash ?? "",
                ["preset"] = s?.Preset ?? "",
                ["flags"] = s?.Flags ?? "",
                ["practice"] = c.Practice,
                ["time"] = new Dictionary<string, object>
                {
                    ["started"] = c.Started, ["running"] = c.Running, ["finished"] = c.Finished,
                    ["seconds"] = Math.Floor(c.Seconds), ["final"] = Math.Round(c.Final, 2), ["best"] = Math.Round(c.Best, 2),
                    ["text"] = c.Started ? RunClock.Format(c.Finished ? c.Final : c.Seconds, c.Finished) : "",
                },
            };
            if (Timer.Racing)
            {
                var gap = Timer.Race.Gap(c, Timer.SplitKinds());
                root["race"] = new Dictionary<string, object>
                {
                    ["against"] = Timer.Race.Label, ["final"] = Math.Round(Timer.Race.Rival.Final, 2),
                    ["gap"] = gap is double g ? Math.Round(g, 1) : null, ["ahead"] = gap < 0,
                    ["text"] = gap is double d ? RunRace.Describe(d) : "",
                };
            }
            if (s != null && !onTitle)
            {
                Fill(root, s);
                root["battles"] = c.Battles;
                root["deaths"] = c.Deaths;
            }
            return JsonSerializer.Serialize(root, new JsonSerializerOptions { WriteIndented = true });
        }
    }
}
