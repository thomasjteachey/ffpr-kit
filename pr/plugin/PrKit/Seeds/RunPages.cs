using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEngine;

namespace PrKit.Seeds
{
    using UiRow = SeedScreen.Row;

    // The Track pages of a seed mod's run tools: Timer (the run's time and splits, the timer's, LiveSplit's and the
    // tracker's options), Race (a friend's run of the same seed), Summary, Spoilers (once the run is over) and Practice.
    // Rows are built from the run as it is now; the mod gives its own words and what practice mode offers.
    public sealed class RunPages
    {
        public RunTimer Timer;
        public RunTracker Tracker;
        public RunPractice Practice;
        public Action<string> Say = _ => { };
        public string DataName = "Mod";                     // the mod's folder in BepInEx (help texts)
        public string ConfigName = "mod.cfg";               // its file in BepInEx/config
        public string EndWhen = "the game is over";         // "It ... stops when <EndWhen>."
        public string EndShort = "";                        // what ends it, in a few words
        public string LastSplit = "The end is always the last split.";
        public string TrackerHelp = "Writes the run (seed, time, what's done) to tracker.json once a second when it changes.";
        public Func<string> SpoilerPath = () => null;       // the seed's spoiler log, or null
        public Func<string> NoSpoilers = () => "This seed has no spoiler log.";
        public string PracticeIntro = "Warps and boss refights for learning routes.";
        public Action<List<UiRow>, SeedInfo> PracticeRows = (_, _) => { };   // while practice mode is on

        public List<SeedScreen.ListPage> All() => new List<SeedScreen.ListPage>
        {
            new SeedScreen.ListPage { Title = "Timer", Rows = TimerRows },
            new SeedScreen.ListPage { Title = "Race a friend", Rows = RaceRows },
            new SeedScreen.ListPage { Title = "Summary", Rows = SummaryRows },
            new SeedScreen.ListPage { Title = "Spoilers", Rows = SpoilerRows },
            new SeedScreen.ListPage { Title = "Practice", Rows = PracticePage },
        };

        static UiRow Head(string label) => new UiRow { Header = true, Label = label };

        // --- Timer: this run's time and splits, then the timer's options --------------------

        public List<UiRow> TimerRows()
        {
            var rows = new List<UiRow>();
            var c = Timer.Clock;
            var s = Timer.Seed();
            rows.Add(Head(s == null ? "No seed." : $"Seed {s.SeedText}  {s.Hash}"));
            if (s != null)
            {
                string help = "Load-free time: map and save loads don't count, so a PC and a Steam Deck can race the same seed. " +
                              $"It starts at a New Game, carries on across saves and restarts, and stops when {EndWhen}.";
                rows.Add(new UiRow
                {
                    Label = c.Finished ? "Final time" : "Time", Indent = 1, Help = help,
                    Value = !c.Started ? "Starts at a New Game" : RunClock.Format(c.Finished ? c.Final : c.Seconds),
                });
                if (c.Best > 0) rows.Add(new UiRow { Label = "Best on this seed", Value = RunClock.Format(c.Best), Indent = 1, Help = help });
                if (c.Splits.Count > 0)
                {
                    rows.Add(Head("Splits"));
                    double prev = 0;
                    foreach (var sp in c.Splits)
                    {
                        rows.Add(new UiRow { Label = sp.Name, Value = $"{RunClock.Format(sp.Time)}   (+{RunClock.Format(sp.Time - prev)})", Indent = 1 });
                        prev = sp.Time;
                    }
                }
            }
            rows.Add(Head("Options"));
            rows.Add(new UiRow
            {
                Label = "Timer on screen", Value = Timer.Show ? "On" : "Off", Indent = 1,
                Help = "The run's time in the screen's top right corner.",
                Activate = Timer.ToggleShow, Step = (d, n) => Timer.ToggleShow(),
            });
            rows.Add(new UiRow
            {
                Label = "Split on", Value = Timer.SplitsLabel, Indent = 1,
                Help = "When a split is taken, here and in LiveSplit. " + LastSplit,
                Activate = () => Timer.StepSplits(1), Step = (d, n) => Timer.StepSplits(d),
            });
            rows.Add(new UiRow
            {
                Label = "LiveSplit", Value = Timer.LiveSplitOn ? "On" : "Off", Indent = 1,
                Help = "Starts LiveSplit's timer at a New Game, splits for you, and sets its Game Time to this load-free time. " +
                       "In LiveSplit: right-click > Control > Start TCP Server (once per LiveSplit start). Compare against Game Time to see it.",
                Activate = Timer.ToggleLiveSplit, Step = (d, n) => Timer.ToggleLiveSplit(),
            });
            if (Timer.LiveSplitOn)
                rows.Add(new UiRow
                {
                    Label = "LiveSplit server", Value = Timer.LiveSplitStatus, Indent = 2, Disabled = true,
                    Help = $"Port {Timer.Port} (BepInEx/config/{ConfigName}, [LiveSplit] Port).",
                });
            rows.Add(new UiRow
            {
                Label = "Autotracker file", Value = Tracker.FileOn ? "On" : "Off", Indent = 1, Help = TrackerHelp,
                Activate = Tracker.ToggleFile, Step = (d, n) => Tracker.ToggleFile(),
            });
            rows.Add(new UiRow
            {
                Label = "Autotracker web server", Value = Tracker.ServerOn ? Tracker.ServerStatus : "Off", Indent = 1,
                Help = $"The same JSON at http://127.0.0.1:{Tracker.Port}/tracker.json and an overlay at http://127.0.0.1:{Tracker.Port}/ " +
                       "(an OBS browser source). This computer only; the port is [Tracker] Port.",
                Activate = Tracker.ToggleServer, Step = (d, n) => Tracker.ToggleServer(),
            });
            rows.Add(new UiRow
            {
                Label = "Soft reset", Value = "L1+R1+Start+Select or F8", Indent = 1, Disabled = true,
                Help = "Hold for half a second: back to the title screen (not in menus, shops or loads). The timer carries on.",
            });
            return rows;
        }

        // --- Race: a friend's finished run on this seed -----------------------------------------

        public List<UiRow> RaceRows()
        {
            var rows = new List<UiRow>();
            var s = Timer.Seed();
            var c = Timer.Clock;
            if (s == null) { rows.Add(Head("Make a seed first: a run only races runs of the same seed.")); return rows; }
            var race = Timer.Race;
            if (race == null) rows.Add(Head("Race a run a friend sent you, on the same seed and options. No run picked yet."));
            else
            {
                rows.Add(Head($"Racing {race.Label}: final time {RunClock.Format(race.Rival.Final)}"));
                var kinds = Timer.SplitKinds();
                if (c.Practice) rows.Add(new UiRow { Label = "This is a practice run: it doesn't race.", Disabled = true, Indent = 1 });
                else if (!c.Started) rows.Add(new UiRow { Label = "The race starts with your New Game.", Disabled = true, Indent = 1 });
                else
                {
                    var gap = race.Gap(c, kinds);
                    rows.Add(new UiRow
                    {
                        Label = c.Finished ? "Result" : "Now", Value = gap is double g ? RunRace.Describe(g) : "nothing to compare yet", Indent = 1,
                        Help = "Your splits against theirs, in load-free time: your 5th against their 5th, whatever each was. " +
                               "What counts as a split is the Timer page's \"Split on\"; change it to compare something else.",
                    });
                    if (!c.Finished)
                    {
                        var (time, number) = race.Next(c, kinds);
                        rows.Add(new UiRow { Label = number > 0 ? $"Their split {number}" : "Their finish", Value = "at " + RunClock.Format(time), Indent = 1 });
                    }
                    int n = 0;
                    foreach (var l in race.Lines(c, kinds, Timer.NameOfEnd(c.End)))
                    {
                        n++;
                        var same = race.Same(l.Kind, l.Key);
                        rows.Add(new UiRow
                        {
                            Label = l.Name, Value = $"{RunClock.Format(l.Mine)}   {(l.Gap is double lg ? RunRace.Describe(lg) : "no split to compare")}", Indent = 1,
                            Help = (l.Theirs is double t ? (l.Kind == "" ? "They finished" : $"Their split {n} was") + $" at {RunClock.Format(t)}. " : "They finished with fewer splits. ") +
                                   (l.Kind == "" ? "" : same is double st ? $"They did this one at {RunClock.Format(st)}." : "They didn't do this one."),
                        });
                    }
                    if (c.Finished && race.Rival.End != c.End)
                        rows.Add(new UiRow { Label = $"Their run ended another way: {Timer.NameOfEnd(race.Rival.End)}", Disabled = true, Indent = 1 });
                }
                if (race.Rival.ModVersion != Timer.Version)
                    rows.Add(new UiRow { Label = $"Their version was {race.Rival.ModVersion}, yours is {Timer.Version}", Disabled = true, Indent = 1 });
                rows.Add(new UiRow { Label = "Stop racing it", Indent = 1, Activate = () => { Timer.SetRace(null); Say("No race on this seed."); } });
            }

            var found = Timer.FindRuns();
            rows.Add(Head(found.Count == 0 ? "No run files found" : "Run files (A: race it)"));
            string where = $"Put a friend's file ({RunFile.Extension}) into BepInEx/{DataName}/races, or leave it in Downloads or on the Desktop.";
            foreach (var f in found)
            {
                var file = f;
                rows.Add(new UiRow
                {
                    Label = file.Label, Indent = 1, Disabled = file.Error != null,
                    Value = file.Run == null ? "not a run" : file.Error != null ? "another seed" : RunClock.Format(file.Run.Final),
                    Help = file.Error ?? $"Final time {RunClock.Format(file.Run.Final)}, the same seed and hash as yours. {Path.GetFileName(file.Path)}",
                    Activate = () =>
                    {
                        var why = Timer.SetRace(file.Run, file.Label);
                        if (why != null) { Say(why); return; }
                        bool show = !Timer.Show;
                        if (show) Timer.ToggleShow();
                        Say($"Racing {file.Label} ({RunClock.Format(file.Run.Final)})." + (show ? " The timer on screen is on now." : ""));
                    },
                });
            }
            rows.Add(new UiRow { Label = "Open the races folder", Indent = 1, Help = where, Activate = OpenRaces });
            rows.Add(Head("Your run"));
            bool mine = Timer.MyRun() != null;
            rows.Add(new UiRow
            {
                Label = "Save this run for friends", Indent = 1, Disabled = !mine,
                Help = mine ? $"Writes it to BepInEx/{DataName}/races (a finished run is also saved there by itself): send that file to a friend. " +
                              "It holds the seed and your times, no rewards."
                            : c.Practice ? "A practice run can't be raced." : "Once this run is finished.",
                Activate = () => Say(Timer.SaveRun(out var error) is string path ? "Saved: " + path : error),
            });
            return rows;
        }

        void OpenRaces()
        {
            var dir = Timer.Races;
            if (dir == null) return;
            try { Directory.CreateDirectory(dir); Application.OpenURL("file:///" + dir.Replace('\\', '/')); Say(dir); }
            catch (Exception e) { Say("Couldn't open it: " + e.Message); }
        }

        // --- Summary -----------------------------------------------------------------------------

        public List<UiRow> SummaryRows()
        {
            var rows = new List<UiRow>();
            var c = Timer.Clock;
            var s = Timer.Seed();
            if (s == null || !c.Started) { rows.Add(Head(s == null ? "No seed." : "The summary starts with a New Game.")); return rows; }
            rows.Add(Head((c.Finished ? "Run over" : $"The run so far (complete when {EndWhen})") + (c.Practice ? "  -  PRACTICE RUN" : "")));
            rows.Add(new UiRow { Label = c.Finished ? "Final time" : "Time", Value = RunClock.Format(c.Finished ? c.Final : c.Seconds), Indent = 1 });
            if (Timer.Racing && Timer.Race.Gap(c, Timer.SplitKinds()) is double gap)
                rows.Add(new UiRow { Label = $"Against {Timer.Race.Label}", Value = RunRace.Describe(gap), Indent = 1, Help = "Each split is on the Race page." });
            rows.Add(new UiRow { Label = "Battles", Value = $"{c.Battles}", Indent = 1 });
            rows.Add(new UiRow { Label = "Party KOs", Value = $"{c.Deaths}", Indent = 1, Help = "Party members knocked out in battle." });
            rows.Add(new UiRow
            {
                Label = "Copy for Discord", Indent = 1,
                Help = "The summary as a Discord message (a code block, cut to fit 2000 characters) on the clipboard." +
                       (c.Finished && !Timer.Testing() ? $" The whole summary is also in {Timer.SummaryPath}." : ""),
                Activate = () => { GUIUtility.systemCopyBuffer = Timer.SummaryText(1900); Say("Summary copied: paste it into Discord."); },
            });
            foreach (var kind in Timer.Kinds)
            {
                var evs = c.Of(kind.Id).ToList();
                if (evs.Count == 0) continue;
                rows.Add(Head($"{kind.Heading} in the order done ({evs.Count})"));
                foreach (var e in evs) rows.Add(new UiRow { Label = e.Name, Value = RunClock.Format(e.Time, false), Indent = 1 });
            }
            return rows;
        }

        // --- Spoilers: the seed's spoiler log, once the run is over ------------------------------

        string spoilerPath;
        DateTime spoilerTime;
        List<string> spoilerLines = new List<string>();

        public List<UiRow> SpoilerRows()
        {
            var rows = new List<UiRow>();
            var path = SpoilerPath();
            if (path == null) { rows.Add(Head(NoSpoilers())); return rows; }
            if (!Timer.SpoilersOpen)
            {
                rows.Add(Head("The spoiler log stays hidden until this run is over" + (EndShort == "" ? "." : $" ({EndShort}).")));
                return rows;
            }
            try
            {
                var t = File.GetLastWriteTimeUtc(path);
                if (path != spoilerPath || t != spoilerTime)
                {
                    spoilerPath = path; spoilerTime = t;
                    spoilerLines = new List<string>();
                    foreach (var raw in File.ReadLines(path).Take(6000))
                    {
                        var line = raw.TrimEnd();
                        while (line.Length > 110) { spoilerLines.Add(line.Substring(0, 110)); line = "    " + line.Substring(110); }
                        spoilerLines.Add(line);
                    }
                }
            }
            catch (Exception e) { rows.Add(Head("Couldn't read the spoiler log: " + e.Message)); return rows; }
            rows.Add(new UiRow
            {
                Label = "Open in a text editor", Help = path,
                Activate = () => Application.OpenURL("file:///" + path.Replace('\\', '/')),
            });
            foreach (var l in spoilerLines) rows.Add(new UiRow { Label = l == "" ? " " : l, Disabled = true });
            return rows;
        }

        // --- Practice --------------------------------------------------------------------------------

        bool practiceSure;

        public List<UiRow> PracticePage()
        {
            var rows = new List<UiRow>();
            var s = Timer.Seed();
            rows.Add(Head(PracticeIntro));
            if (s == null || !Timer.Clock.Running) { rows.Add(Head("Start a New Game on a seed first.")); return rows; }
            if (!Practice.On)
            {
                rows.Add(new UiRow
                {
                    Label = "Practice mode", Value = practiceSure ? "This run becomes a practice run: A again" : "Off",
                    Help = "Turning it on marks this run as practice until the next New Game: the timer shows it, LiveSplit gets no more splits, " +
                           "no best time is kept and the summary says so.",
                    Activate = () => { if (!practiceSure) { practiceSure = true; return; } practiceSure = false; Timer.SetPractice(); Say("Practice mode on."); },
                    Step = (d, n) => practiceSure = false,
                });
                return rows;
            }
            rows.Add(new UiRow { Label = "Practice mode", Value = "On (until the next New Game)", Disabled = true });
            PracticeRows(rows, s);
            return rows;
        }
    }

    // The Seed page's seed of the day / week: "daily-YYYY-MM-DD" / "weekly-YYYY-Www" (RaceSeeds, from the UTC date) with
    // fixed options, through the screen's own Generate, so racers anywhere get the same seed and can compare its hash.
    public sealed class RaceSeedRows
    {
        public Func<SeedLibrary> Lib = () => null;
        public Func<string> Flags = () => "";               // the options, as the screen's Generate sends them
        public Func<string> With = () => "the same options";   // "Everyone who makes daily-... with <With> gets the same game"
        public Func<string> Heading = () => "Race seeds (from today's UTC date)";
        public string MoreHelp = "";
        public Action<string> Make = _ => { };              // generate a seed with this text
        public Action<string, float> Say = (_, _) => { };

        // a seed already made with this text and the race options
        public SeedInfo Made(string text)
        {
            var flags = Flags().Trim();
            return Lib()?.All().FirstOrDefault(s => s.SeedText == text && s.Flags.Trim() == flags && !s.Id.EndsWith("-test"));
        }

        public List<UiRow> Rows(bool title, bool busy)
        {
            var rows = new List<UiRow> { new UiRow { Header = true, Label = Heading() } };
            var with = With();
            foreach (var (label, text) in new[] { ("Seed of the day", RaceSeeds.Daily(DateTime.UtcNow)), ("Seed of the week", RaceSeeds.Weekly(DateTime.UtcNow)) })
            {
                var made = Made(text);
                rows.Add(new UiRow
                {
                    Label = $"{label}: {text}", Indent = 1, Disabled = !title || busy,
                    Value = made == null ? "A: make it" : made.Hash,
                    Help = !title ? "Return to the title screen to make or play it."
                         : $"Everyone who makes {text} with {with} gets the same game: compare the hash ({(made == null ? "shown once it's made" : made.Hash)})." +
                           (MoreHelp == "" ? "" : " " + MoreHelp),
                    Activate = () =>
                    {
                        if (made == null) { Make(text); return; }
                        var err = Lib().Apply(made);
                        Say(err == null ? $"{text} ({made.Hash}) is ready: start a New Game." : "Couldn't apply: " + err, 10);
                    },
                });
            }
            return rows;
        }
    }
}
