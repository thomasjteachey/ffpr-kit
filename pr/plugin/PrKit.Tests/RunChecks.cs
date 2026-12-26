using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Net;
using System.Net.Sockets;
using System.Text;
using System.Threading;
using PrKit.Seeds;

// PrKit/Seeds/RunClock.cs, LiveSplitClient.cs, TrackerServer.cs and RunRace.cs: a seed run's clock and splits, LiveSplit
// against a stand-in server, the tracker's web server, and racing a friend's run file (someone else's file: broken ones too).
static class RunChecks
{
    static void Ok(bool ok, string what) { if (!ok) throw new Exception(what); }
    static void Eq<T>(T want, T got, string what)
    {
        if (!EqualityComparer<T>.Default.Equals(want, got)) throw new Exception($"{what}: want {want}, got {got}");
    }
    static void Near(double want, double? got, string what) => Ok(got is double g && Math.Abs(g - want) < 1e-6, $"{what}: want {want}, got {got}");

    static void To(RunClock c, double seconds) { while (c.Seconds < seconds - 1e-9) c.Tick(Math.Min(0.1, seconds - c.Seconds), true); }

    public static void Clock()
    {
        var c = new RunClock();
        c.Tick(1, true);
        Eq(0.0, c.Seconds, "nothing counts before a New Game");
        c.Start();
        c.Tick(0.05, true); c.Tick(2.5, true); c.Tick(1, false);
        Near(0.15, c.Seconds, "a stall counts one long frame, a load nothing");
        Ok(c.AddEvent("item", "1", "What the seed starts with", atStart: true) && !c.AddEvent("item", "1", "again"), "an event once per kind and key");
        To(c, 10);
        Ok(c.AddEvent("boss", "1", "First boss") && c.AddSplit("boss:1", "First boss") && !c.AddSplit("boss:1", "First boss"), "a split once per key");
        To(c, 20);
        Ok(c.Finish("The last fight", "early", 18), "finish");
        Near(18, c.Final, "the end's own time, just before now");
        Ok(!c.Finish() && c.Splits.Last().Key == "final" && c.Splits.Last().Name == "The last fight" && c.End == "early", "the last split, once");
        var back = RunClock.FromJson(c.ToJson());
        Ok(back.Finished && back.End == "early" && back.Events[0].AtStart && !back.Events[1].AtStart && back.Best == 18, "json round trip");
        back.Start();
        Ok(back.End == "" && back.Events.Count == 0 && back.Runs == 2, "a New Game starts over");
        To(back, 30);
        back.AddEvent("boss", "1", "First boss");
        back.Finish("End", "", 25);
        Near(30, back.Final, "never before the last thing done");
        Near(18, back.Best, "a slower run keeps the best");
        var text = c.Summary("Title", "Seed x", headings: new[] { ("boss", "Bosses beaten"), ("nothing", "Nothing") });
        Ok(text.Contains("Final time 0:18.00 (load-free)") && text.Contains("Bosses beaten (1)\n    0:10  First boss") && !text.Contains("Nothing"), "summary: " + text);
        Eq("weekly-2026-W53", RaceSeeds.Weekly(new DateTime(2027, 1, 1, 0, 0, 0, DateTimeKind.Utc)), "ISO weeks");
        Eq("daily-2026-12-26", RaceSeeds.Daily(new DateTime(2026, 12, 26, 23, 59, 0, DateTimeKind.Utc)), "the day");
    }

    // splits every 10 s: a boss at 10, a check at 20, a boss at 30 ... , finished at `final`
    static RunClock Made(double final, params (string Kind, string Key, double At)[] events)
    {
        var c = new RunClock();
        c.Start();
        foreach (var (kind, key, at) in events) { To(c, at); c.AddEvent(kind, key, "Name of " + key); }
        if (final > 0) { To(c, final); c.Finish(); }
        return c;
    }

    static readonly string[] Bosses = { "boss" };

    static RunFile File1(double final = 100) =>
        RunFile.From(Made(final, ("boss", "a", 10), ("check", "7", 20), ("boss", "b", 40), ("boss", "c", 70)), "Some Mod", "1.2", "seed-1", "x:1 y", "ABCD");

    public static void RaceFiles()
    {
        var run = File1();
        var text = run.Write();
        Ok(!text.Contains("Name of"), "no names in the file");
        var back = RunFile.Read(text, out var error);
        Eq(null, error, "reads back");
        Ok(back.Mod == "Some Mod" && back.ModVersion == "1.2" && back.Seed == "seed-1" && back.Flags == "x:1 y" && back.Hash == "ABCD" && back.Final == 100, "its fields");
        Eq("boss a 10|check 7 20|boss b 40|boss c 70", string.Join("|", back.Items.Select(i => $"{i.Kind} {i.Key} {i.Time:0.##}")), "its events");
        // which seed
        Eq(null, back.Refuse("Some Mod", "seed-1", " x:1  y ", "ABCD"), "the same seed");
        Ok(back.Refuse("Other", "seed-1", "x:1 y", "ABCD").Contains("another mod (Some Mod)"), "another mod");
        Ok(back.Refuse("Some Mod", "seed-2", "x:1 y", "ABCD").Contains("another seed: seed-1. Yours is seed-2"), "another seed");
        Ok(back.Refuse("Some Mod", "seed-1", "x:2 y", "ABCD").Contains("other options"), "other options");
        Ok(back.Refuse("Some Mod", "seed-1", "x:1 y", "FFFF").Contains("hash isn't (ABCD; yours FFFF)"), "another hash");
        Eq(null, back.Refuse("Some Mod", "seed-1", "x:1 y z", "ABCD", f => f.Replace(" z", "").Trim()), "the mod's own way to compare options");
        // only a finished, real run
        var c = Made(0, ("boss", "a", 10));
        Eq(null, RunFile.From(c, "m", "1", "s", "", ""), "not finished");
        c.Practice = true;
        c.Finish();
        Eq(null, RunFile.From(c, "m", "1", "s", "", ""), "a practice run");
        var start = new RunClock();
        start.Start();
        start.AddEvent("item", "1", "at the start", atStart: true);
        To(start, 5);
        start.Finish();
        Eq(0, RunFile.From(start, "m", "1", "s", "", "").Items.Count, "what the seed starts with isn't a split");
        // names
        Eq("some-mod_a-b-c_1-02-03.run.json", RunFile.FileName("some-mod", " a/b\\c ", 3723.9), "a file name");
        Eq("Dana", RunFile.LabelFor(@"C:\x\Dana.run.json"), "a label");
        Eq("bbold", RunFile.LabelFor("<b>bold\u202e.run.json"), "a label can't format or turn the text");
        Eq("run", RunFile.LabelFor(".run.json"), "a file with no name");
    }

    public static void BrokenRaceFiles()
    {
        var good = File1().Write();
        void Refused(string text, string why, string what)
        {
            var r = RunFile.Read(text, out var error);
            Ok(r == null && error != null && error.Contains(why), $"{what}: got {(r == null ? error : "a run")}");
        }
        string With(string from, string to) { Ok(good.Contains(from), "the good file has " + from); return good.Replace(from, to); }
        Refused("", "empty", "empty");
        Refused(null, "empty", "nothing");
        Refused("hello", "isn't a run file", "not JSON");
        Refused(good.Substring(0, good.Length / 2), "isn't a run file", "cut short");
        Refused("[]", "isn't a run file", "an array");
        Refused("null", "isn't a run file", "null");
        Refused("{\"format\":\"other\"}", "isn't a run file", "another format");
        Refused("{\"format\":5}", "isn't a run file", "the format a number");
        Refused(With("\"version\": 1", "\"version\": 9"), "newer version", "a newer file");
        Refused(With("\"version\": 1", "\"version\": \"1\""), "no version", "the version a text");
        Refused(With("\"final\": 100", "\"final\": 0"), "no final time", "no time");
        Refused(With("\"final\": 100", "\"final\": -5"), "no final time", "a negative time");
        Refused(With("\"final\": 100", "\"final\": 1e999"), "no final time", "an endless time");
        Refused(With("\"final\": 100", "\"final\": 99999999"), "no final time", "years");
        Refused(With("\"final\": 100", "\"final\": null"), "no final time", "a null time");
        Refused(With("\"final\": 100", "\"final\": 50"), "time is wrong", "an event after the finish");
        Refused(With("\"time\": 10", "\"time\": -1"), "time is wrong", "an event before the start");
        Refused(With("\"time\": 10", "\"time\": \"10\""), "time is wrong", "a time that's a text");
        Refused(With("\"key\": \"b\"", "\"key\": \"a\""), "there twice", "the same boss twice");
        Refused(With("\"key\": \"b\"", "\"key\": 5"), "no name", "a key that's a number");
        Refused(With("\"seed-1\"", "\"\""), "seed is missing", "no seed");
        Refused(With("\"seed-1\"", "\"" + new string('s', 5000) + "\""), "seed is missing", "a seed too long");
        Ok(RunFile.Read(With("\"seed-1\"", "\"" + new string('s', 300) + "\""), out _)?.Seed.Length == 300, "a player's own long seed text reads back");
        Refused(With("\"events\": [", "\"events\": 5, \"other\": ["), "no events", "events a number");
        Refused(With("\"events\": [", "\"events\": [7, "), "event isn't one", "an event a number");
        Refused(With("\"events\": [", "\"events\": [" + string.Concat(Enumerable.Repeat("{},", 2001))), "too many events", "too many");
        Refused("{\"format\":\"ffpr-run\",\"a\":" + new string('[', 5000) + new string(']', 5000) + "}", "isn't a run file", "nested deep");
        Refused(With("\"seed-1\"", "\"\\ud800\""), "damaged", "half a character");
        Refused(new string(' ', RunFile.MaxBytes) + good, "too big", "too big");
        // what's shown is cleaned
        var tagged = RunFile.Read(With("\"seed-1\"", "\"<size=99>x\\n\\u202e`y</size>\""), out _);
        Eq("size=99xy/size", tagged.Seed, "no tags, new lines or turned text");
        // files
        var dir = Path.Combine(Path.GetTempPath(), "prkit-runs-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(dir);
        try
        {
            var path = Path.Combine(dir, "Dana.run.json");
            File.WriteAllText(path, good, new UTF8Encoding(true));
            Ok(RunFile.ReadFile(path, out var error)?.Final == 100, "a file with a byte order mark: " + error);
            File.WriteAllBytes(path, new byte[RunFile.MaxBytes + 1]);
            Ok(RunFile.ReadFile(path, out error) == null && error.Contains("too big"), "a big file isn't read: " + error);
            File.WriteAllBytes(path, new byte[] { 0xff, 0x00, 0x13, 0x80 });
            Ok(RunFile.ReadFile(path, out error) == null && error.Contains("isn't a run file"), "bytes: " + error);
            Ok(RunFile.ReadFile(Path.Combine(dir, "none.run.json"), out error) == null && error.Contains("can't be read"), "no file: " + error);
            Ok(RunFile.ReadFile(dir, out error) == null && error.Contains("can't be read"), "a folder: " + error);
        }
        finally { Directory.Delete(dir, true); }
    }

    public static void RaceGaps()
    {
        var race = new RunRace(File1(), "Dana");      // bosses at 10, 40, 70; finished at 100
        var me = new RunClock();
        Eq(null, race.Gap(me, Bosses), "before a New Game");
        me.Start();
        To(me, 5);
        Eq(null, race.Gap(me, Bosses), "nothing to compare yet");
        Eq((10.0, 1), race.Next(me, Bosses), "their first split");
        To(me, 12);
        Near(2, race.Gap(me, Bosses), "behind once their first split's time has passed");
        To(me, 15);
        me.AddEvent("boss", "c", "Another boss");
        Near(5, race.Gap(me, Bosses), "the first split, whatever it was");
        To(me, 30);
        Near(5, race.Gap(me, Bosses), "between splits the last gap stays");
        me.AddEvent("check", "7", "A check");
        Near(5, race.Gap(me, Bosses), "a check isn't a split when only bosses are");
        Near(10, race.Gap(me, new[] { "boss", "check" }), "and is one when checks count: 30 against their 2nd at 20");
        me.AddEvent("boss", "a", "Boss A");
        Near(-10, race.Gap(me, Bosses), "ahead: 30 against 40");
        To(me, 65);
        Near(-10, race.Gap(me, Bosses), "still ahead before their third");
        To(me, 72);
        Near(2, race.Gap(me, Bosses), "their third has passed");
        Near(10, race.Same("boss", "a"), "when they did the same thing");
        Eq(null, race.Same("boss", "x"), "something they never did");
        me.AddEvent("boss", "b", "Boss B");
        me.AddEvent("boss", "x", "A fourth");
        Eq((100.0, 0), race.Next(me, Bosses), "after their last split comes their finish");
        var lines = race.Lines(me, Bosses, "End");
        Ok(lines.Count == 4 && lines[3].Theirs == null && lines[3].Gap == null, "a split they never had has no gap");
        To(me, 90);
        me.Finish();
        Near(-10, race.Gap(me, Bosses), "won");
        lines = race.Lines(me, Bosses, "End");
        Ok(lines.Count == 5 && lines[4].Name == "End" && Math.Abs(lines[4].Gap.Value + 10) < 1e-6, "the finish against the finish");
        var text = me.Summary("T", "S", race: race.Summary(me, Bosses, "End"));
        Ok(text.Contains("Race against Dana (1:40.00): won, 0:10.0 ahead\n") && text.Contains("Splits against Dana\n    0:15  0:05.0 behind     Another boss\n") &&
           text.Contains("    1:12  -                 A fourth\n    1:30  0:10.0 ahead      End\n"), "the summary: " + text);
        Ok(!text.Contains("boss b"), "nothing of theirs by name");
        var tie = Made(100, ("boss", "a", 10));
        Ok(race.Summary(tie, Bosses, "End").Head.EndsWith("a tie"), "a tie");
        tie.Practice = true;
        Ok(race.Summary(tie, Bosses, "End") == null && race.Gap(tie, Bosses) == null, "a practice run doesn't race");
        Eq("even", RunRace.Describe(0.01), "even");
        Eq("1:02:03.5 behind", RunRace.Describe(3723.5), "hours");
        // a race only against the finish
        var last = Made(120, ("boss", "a", 10));
        Near(20, race.Gap(last, Array.Empty<string>()), "no splits wanted: the finish only");
    }

    public static void Tracker()
    {
        var log = new List<string>();
        var srv = new TrackerServer { Tag = "[mod]", Log = m => { lock (log) log.Add(m); }, Overlay = TrackerServer.OverlayPage("My tracker", "'Bosses '+(j.bosses||0)") };
        Ok(srv.Start(0) && srv.Port > 0, "a free port");
        string Get(string method, string path)
        {
            using var t = new TcpClient();
            t.Connect("127.0.0.1", srv.Port);
            var st = t.GetStream();
            var b = Encoding.ASCII.GetBytes($"{method} {path} HTTP/1.1\r\nHost: x\r\n\r\n");
            st.Write(b, 0, b.Length);
            return new StreamReader(st).ReadToEnd();
        }
        srv.Json = "{\"seed\":\"abc\"}";
        Ok(Get("GET", "/tracker.json").EndsWith("{\"seed\":\"abc\"}"), "the JSON");
        var page = Get("GET", "/");
        Ok(page.Contains("<title>My tracker</title>") && page.Contains("innerHTML='Bosses '+(j.bosses||0);") && !page.Contains("{COUNTS}"), "the overlay");
        Ok(Get("GET", "/x").StartsWith("HTTP/1.1 404") && Get("POST", "/").StartsWith("HTTP/1.1 405"), "404, 405");
        srv.Stop();
        lock (log) Ok(log.Count == 1 && log[0].StartsWith("[mod] tracker: serving"), "the log: " + string.Join(" | ", log));
    }

    // LiveSplit's TCP server, as far as the client uses it
    public static void LiveSplit()
    {
        var listener = new TcpListener(IPAddress.Loopback, 0);
        listener.Start();
        var lines = new List<string>();
        var thread = new Thread(() =>
        {
            try
            {
                using var client = listener.AcceptTcpClient();
                var st = client.GetStream();
                var r = new StreamReader(st, Encoding.UTF8);
                string line;
                while ((line = r.ReadLine()) != null)
                {
                    lock (lines) lines.Add(line);
                    if (line == "getcurrenttimerphase") { var b = Encoding.UTF8.GetBytes("Running\r\n"); st.Write(b, 0, b.Length); }
                }
            }
            catch (Exception) { }
        }) { IsBackground = true };
        thread.Start();
        bool Saw(string line)
        {
            var until = DateTime.UtcNow.AddSeconds(5);
            while (DateTime.UtcNow < until) { lock (lines) if (lines.Contains(line)) return true; Thread.Sleep(10); }
            return false;
        }
        using var ls = new LiveSplitClient { Port = ((IPEndPoint)listener.LocalEndpoint).Port, RetryMs = 50, Enabled = true };
        ls.Resume(61.5, true);      // before the connect: it catches up
        ls.Start();
        Ok(Saw("setgametime 0:01:01.500") && Saw("unpausegametime"), "a run carried on");
        ls.Split(70);
        ls.Final(80);
        Ok(Saw("setgametime 0:01:20.000") && Saw("pausegametime"), "the finish");
        lock (lines) Ok(lines.Count(l => l == "split") == 2 && !lines.Contains("starttimer"), "two splits, no second start: " + string.Join(" ", lines));
        listener.Stop();
    }
}
