using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Net;
using System.Net.Sockets;
using System.Text;
using System.Threading;

namespace PrKit.Seeds
{
    // The `seedrun` harness command: a seed mod's run tools (RunTimer, RunTracker, SoftReset, RunPractice, RunPages) driven and
    // read by a test run, one short answer each. Test runs change none of the player's settings and write none of their files:
    // the shown clock, the splits, LiveSplit's server, the tracker's file and the races folder are the test's own.
    //   status                          the clock, the splits, the corner's lines, LiveSplit's and the tracker's state
    //   record                          what the run's record has, in order
    //   show on|off, splits <choice>    the clock on screen; what splits
    //   livesplit [stop]                a stand-in LiveSplit server in the game; again: what it was sent
    //   tracker [stop]                  the tracker's file and server on; again: what both say
    //   page <title>                    a Track page's rows
    //   race <first> <second> <final>   a friend's run of this seed with these split times, found among an unreadable file
    //                                   and one of another seed, and raced; `race save`: this run as a file; `race stop`
    //   practice, reset, finish [end]   practice mode on; the soft reset's buttons held until the title; the run over
    //   summary, daily                  the summary's text; the seed of the day and week
    public sealed class RunHarness
    {
        public RunTimer Timer;
        public RunTracker Tracker;
        public SoftReset Reset;
        public RunPages Pages;
        public RaceSeedRows Races;       // null: the mod has none
        public Func<string> Dir = () => Path.GetTempPath();   // where a test's own files go

        public void Register() => Harness.Register("seedrun", Run,
            "seedrun [status|record|show on|off|splits <choice>|livesplit [stop]|tracker [stop]|page <title>|race <first> <second> <final>|race save|race stop|" +
            "practice|reset|finish [end]|summary|daily]: the seed run's timer, tracker, race, soft reset and practice mode");

        string Run(string[] a)
        {
            if (!TestRun.Running) return "seedrun: only in a test run";
            var what = a.Length > 0 ? a[0] : "status";
            var rest = string.Join(" ", a.Skip(1));
            switch (what)
            {
                case "status": return "seedrun: " + Status();
                case "record": return "seedrun record: " + (Timer.Clock.Events.Count == 0 ? "empty" : string.Join("; ", Timer.Clock.Events.Select(e =>
                    $"{e.Kind} {e.Name} {(e.AtStart ? "start" : RunClock.Format(e.Time))}")));
                case "show": Timer.TestShow = rest != "off"; return "seedrun: clock on screen " + (Timer.Show ? "on" : "off");
                case "splits": Timer.TestSplits = rest == "" ? null : rest; return "seedrun: splits on " + Timer.SplitsLabel;
                case "livesplit": return LiveSplit(rest == "stop");
                case "tracker": return Track(rest == "stop");
                case "page": return Page(rest);
                case "race": return Race(a.Skip(1).ToArray());
                case "practice": Timer.SetPractice(); return "seedrun: practice " + Timer.Clock.Practice;
                case "reset": Reset.TestHold = true; resets = Reset.Resets; return $"seedrun: reset held; {resets} before";
                case "finish": Timer.Finish(rest); return "seedrun: " + Status();
                case "summary": return "seedrun summary: " + Timer.SummaryText().Replace("\r", "").Replace("\n", " | ") + $"; for a message: {Timer.SummaryText(1900).Length} characters";
                case "daily": return Races == null ? "seedrun: no race seeds" : "seedrun daily: " + Text(Races.Rows(true, false)) + "; options: " + Races.Flags();
                default: return "seedrun: unknown: " + what;
            }
        }

        int resets;    // before the one held now

        string Status()
        {
            if (Reset.TestHold && Reset.Resets > resets) Reset.TestHold = false;
            // refused (a map was just loading): let go and hold again, as a player does
            else if (Reset.TestHold && Reset.Last.StartsWith("refused")) { Reset.TestHold = false; Reset.Last = "again"; }
            else if (!Reset.TestHold && Reset.Last == "again") Reset.TestHold = true;
            var c = Timer.Clock;
            var race = Timer.CornerRace();
            return $"{Timer.Report()}; end {(c.Finished ? Timer.NameOfEnd(c.End) : "-")}, runs {c.Runs}, battles {c.Battles}, practice {c.Practice}, final {RunClock.Format(c.Final)}; " +
                   $"corner [{Timer.CornerText() ?? ""}] [{race?.Text ?? ""}]; record {string.Join(", ", Timer.Kinds.Select(k => $"{k.Id} {c.Of(k.Id).Count()}"))}; " +
                   $"tracker {Tracker.ServerStatus}; reset {(Reset.Last == "" ? "none" : Reset.Last)} ({Reset.Resets})";
        }

        static string Text(IEnumerable<SeedScreen.Row> rows) => string.Join(" | ", rows.Select(r => (r.Disabled ? "-" : "") + r.Label + (r.Value == "" ? "" : ": " + r.Value)));

        string Page(string title)
        {
            var page = Pages.All().FirstOrDefault(p => p.Title.StartsWith(title, StringComparison.OrdinalIgnoreCase));
            if (page == null) return "seedrun: no page " + title;
            var rows = page.Rows();
            return $"seedrun page {page.Title}: {rows.Count} rows: {Text(rows)}";
        }

        // --- a stand-in for LiveSplit's TCP server ---------------------------------------------------------------

        TcpListener listener;
        readonly List<string> heard = new List<string>();

        string LiveSplit(bool stop)
        {
            if (stop)
            {
                Timer.TestPort = 0;
                try { listener?.Stop(); } catch (Exception) { }
                listener = null;
                return "seedrun livesplit: stopped";
            }
            if (listener != null) lock (heard) return $"seedrun livesplit: {Timer.LiveSplitStatus}; heard {heard.Count}: {string.Join(", ", heard)}";
            var l = listener = new TcpListener(IPAddress.Loopback, 0);
            l.Start();
            Timer.TestPort = ((IPEndPoint)l.LocalEndpoint).Port;
            new Thread(() =>
            {
                try
                {
                    using var c = l.AcceptTcpClient();
                    using var s = c.GetStream();
                    var r = new StreamReader(s, Encoding.UTF8);
                    while (r.ReadLine() is string line)
                    {
                        lock (heard) heard.Add(line);
                        if (line != "getcurrenttimerphase") continue;
                        var b = Encoding.UTF8.GetBytes("NotRunning\r\n");
                        s.Write(b, 0, b.Length);
                    }
                }
                catch (Exception) { }
            }) { IsBackground = true }.Start();
            return "seedrun livesplit: listening";
        }

        // --- the tracker: its file and its web server --------------------------------------------------------------

        string Track(bool stop)
        {
            if (stop) { Tracker.TestStop(); return "seedrun tracker: stopped"; }
            if (!Tracker.TestServer) { Tracker.TestServer = true; return "seedrun tracker: starting"; }
            if (Tracker.ServerPort == 0 || !File.Exists(Tracker.FilePath)) return "seedrun tracker: not up yet";
            var file = File.ReadAllText(Tracker.FilePath);
            var served = Get(Tracker.ServerPort, "/tracker.json", out var head);
            var page = Get(Tracker.ServerPort, "/", out var pageHead);
            return $"seedrun tracker: {head.Split('\r')[0]}, file {(served == file ? "same" : "differs")}, any site may read it {head.Contains("Access-Control-Allow-Origin: *")}, " +
                   $"overlay {(pageHead.Contains("text/html") && page.Contains("/tracker.json") ? "ok" : "missing")}; " + System.Text.RegularExpressions.Regex.Replace(file, @"\s+", " ");
        }

        static string Get(int port, string path, out string head)
        {
            using var c = new TcpClient();
            c.ReceiveTimeout = c.SendTimeout = 2000;
            c.Connect("127.0.0.1", port);
            var s = c.GetStream();
            var ask = Encoding.ASCII.GetBytes($"GET {path} HTTP/1.1\r\nHost: 127.0.0.1\r\nOrigin: https://tracker.example\r\n\r\n");
            s.Write(ask, 0, ask.Length);
            var all = new StreamReader(s, Encoding.UTF8).ReadToEnd();
            int i = all.IndexOf("\r\n\r\n", StringComparison.Ordinal);
            head = i < 0 ? all : all.Substring(0, i);
            return i < 0 ? "" : all.Substring(i + 4);
        }

        // --- racing -------------------------------------------------------------------------------------------------

        string Race(string[] a)
        {
            var dir = Path.Combine(Dir(), "races-test");
            if (a.Length > 0 && a[0] == "stop")
            {
                Timer.SetRace(null);
                Timer.TestRacesDir = null;
                try { if (Directory.Exists(dir)) { foreach (var f in Directory.GetFiles(dir, "*" + RunFile.Extension)) File.Delete(f); Directory.Delete(dir); } }
                catch (Exception e) { return "seedrun race: " + e.Message; }
                return "seedrun race: stopped";
            }
            if (a.Length > 0 && a[0] == "save")
            {
                Timer.TestRacesDir = dir;
                var path = Timer.SaveRun(out var error);
                if (path == null) return "seedrun race: not saved: " + error;
                var run = RunFile.ReadFile(path, out error);
                return run == null ? "seedrun race: saved but unreadable: " + error
                     : $"seedrun race: saved {Path.GetFileName(path)}: {run.Items.Count} events, final {RunClock.Format(run.Final)}, {Timer.Refuse(run) ?? "a friend can race it"}";
            }
            var s = Timer.Seed();
            if (s == null) return "seedrun race: no seed";
            var t = a.Select(x => double.TryParse(x, System.Globalization.NumberStyles.Float, System.Globalization.CultureInfo.InvariantCulture, out var v) ? v : -1).ToArray();
            if (t.Length != 3 || t.Any(v => v < 0)) return "seedrun race: three times in seconds";
            var kind = Timer.SplitKinds().FirstOrDefault() ?? Timer.Kinds[0].Id;
            RunFile Friend(string seed) => new RunFile
            {
                Mod = Timer.ModId, ModVersion = Timer.Version, Seed = seed, Flags = s.Flags, Hash = s.Hash, Final = t[2],
                Items = new List<RunFile.Item> { new RunFile.Item { Kind = kind, Key = "a", Time = t[0] }, new RunFile.Item { Kind = kind, Key = "b", Time = t[1] } },
            };
            Directory.CreateDirectory(dir);
            Timer.TestRacesDir = dir;
            var good = Friend(s.SeedText).Write();
            File.WriteAllText(Path.Combine(dir, "Dana" + RunFile.Extension), good);
            File.WriteAllText(Path.Combine(dir, "Other" + RunFile.Extension), Friend("another-seed").Write());
            File.WriteAllText(Path.Combine(dir, "Broken" + RunFile.Extension), good.Substring(0, good.Length / 2));
            var names = new[] { "Broken", "Dana", "Other" };
            var found = names.Select(n => (Name: n, Run: RunFile.ReadFile(Path.Combine(dir, n + RunFile.Extension), out var e), Error: e)).ToList();
            var why = string.Join("; ", found.Select(f => $"{f.Name}: {f.Error ?? Timer.Refuse(f.Run) ?? "ok"}"));
            var error2 = Timer.SetRace(found[1].Run, "Dana");
            return $"seedrun race: {why}; {(error2 ?? $"racing {Timer.Race.Label}")}; {Timer.FindRuns().Count} listed";
        }
    }
}
