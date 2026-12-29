using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using BepInEx.Configuration;
using Last.Management;
using Time = UnityEngine.Time;

namespace PrKit.Seeds
{
    // what a seed mod counts in a run, e.g. its bosses: Id in the record ("boss"), Split in the "Split on" setting
    // ("Bosses"), Heading over them in the summary
    public sealed class RunKind
    {
        public string Id = "", Split = "", Heading = "";
        public bool AtStart;    // what a New Game begins with goes into the record too, at 0:00 (never a split)
    }

    // something of a kind that's done in the game right now
    public struct RunDone
    {
        public string Kind, Key, Name;
        public RunDone(string kind, string key, string name) { Kind = kind; Key = key; Name = name; }
    }

    // A seed mod's run timer for racers: a load-free clock per seed (RunClock) that starts at a New Game and stops when
    // the mod says the game is over (Finish), splits on what the player picks of what the mod counts (Kinds, Done), an
    // optional clock in the screen's corner, LiveSplit (LiveSplitClient: autostart, autosplit, game time = ours), and a
    // race against a friend's run of the same seed (RunRace). A run is kept in its seed's folder (run_timer.json), so a
    // restart or an older save carries on from where the clock was. Shown on RunPages. The mod sets the fields once,
    // calls Init, tells it when the title is left (LeftTitle, or Chosen + WatchTitle) and calls Update every frame.
    public sealed class RunTimer
    {
        const string FileName = "run_timer.json", SummaryFile = "run_summary.txt", RaceFile = "run_race.json";

        // --- what a mod sets ----------------------------------------------------------------
        public string Tag = "[run]";
        public string ModId = "Mod";                        // in run files: a run only races runs of the same mod
        public string FileId = "mod";                       // ... and in their names
        public string Version = "";
        public string Title = "Seed run";                   // the summary's first line
        public Func<bool> On = () => true;
        public Func<SeedInfo> Seed = () => null;            // the seed the game plays
        public Func<SeedLibrary> Lib = () => null;
        public Func<bool> Testing = () => TestRun.Running;  // test runs never write the player's files
        public Func<string> RacesDir = () => null;          // finished runs, to send and to race
        public RunKind[] Kinds = Array.Empty<RunKind>();
        public Func<List<RunDone>> Done = () => null;       // what's done now (null: the game can't say yet)
        public string[] SplitChoices = Array.Empty<string>();   // the "Split on" setting's values, kinds joined by commas
        public string DefaultSplits = "";
        public string EndChoice = "End", EndChoiceLabel = "The end only";   // the last of them: no splits but the end
        public string EndName = "The end";                  // the last split's
        public Func<string, string> EndNames = null;        // ... for a run that ended another way (Finish's end)
        public string SplitsSetting = "When a split is taken.";   // the config file's words
        public Func<string, string> PlainFlags = null;      // options as they're compared in a race
        public Action<string> Toast = _ => { };
        public Func<bool> ScreenOpen = () => false;
        public Action KeepDrawing = () => { };              // the corner's clock is on: keep the screen's drawing going

        // --- state --------------------------------------------------------------------------
        ConfigEntry<bool> showEntry, liveSplitEntry;
        ConfigEntry<string> splitsEntry;
        ConfigEntry<int> portEntry;

        RunClock clock = new RunClock();
        string clockSeed;                 // the seed id the clock belongs to
        bool inGame;                      // left the title into a game this session (the clock counts)
        bool titleCounts;                 // on the title from a running game (a game over): it still counts
        bool counting;                    // the last frame counted (for LiveSplit's pause)
        float nextSave, nextPoll;
        bool dirty;
        readonly HashSet<string> seen = new HashSet<string>();   // what was done when this session's polling began
        bool seenReady;
        bool freshRun;                    // a New Game's first poll: what it begins with goes into the record at 0:00
        string lastState = "";
        float nextDeathCheck;
        readonly Dictionary<int, bool> unitDead = new Dictionary<int, bool>();   // this battle's party, by unit index
        LiveSplitClient ls;
        public string TestRacesDir;       // a test's folder of run files (else test runs find and save none)
        public bool TestShow;             // a test's own settings: it never changes the player's
        public string TestSplits;
        public int TestPort;              // a test's stand-in LiveSplit server (test runs connect to nothing else)
        public readonly Dictionary<string, double> StateSeconds = new Dictionary<string, double>();   // seconds per game state (tests)

        public bool Show => Testing() && TestShow || (showEntry?.Value ?? false);
        string Splits => (Testing() ? TestSplits : null) ?? splitsEntry?.Value ?? DefaultSplits;
        public RunClock Clock => clock;
        public bool IsCurrent => Seed()?.Id is string id && id == clockSeed;
        public string LiveSplitStatus => ls == null ? "Off" : ls.Status;
        public string[] LiveSplitSent() => ls?.Sent() ?? Array.Empty<string>();

        public void Init(ConfigFile cfg)
        {
            showEntry = cfg.Bind("Timer", "Show", false, "Show the run's time in the screen's corner (also on the Track menu's Timer page).");
            splitsEntry = cfg.Bind("Timer", "Splits", DefaultSplits, SplitsSetting);
            liveSplitEntry = cfg.Bind("LiveSplit", "Enabled", true,
                "Send the run to LiveSplit's TCP server (in LiveSplit: right-click > Control > Start TCP Server): it starts at a " +
                "New Game, splits, and its Game Time is this load-free time.");
            portEntry = cfg.Bind("LiveSplit", "Port", 16834, "LiveSplit's TCP server port (LiveSplit's Settings > Server Port).");
        }

        bool Want(string kind) =>
            Splits.Split(',').Any(s => s.Trim().Equals(kind, StringComparison.OrdinalIgnoreCase));

        // the kinds that split now
        public HashSet<string> SplitKinds() => new HashSet<string>(Kinds.Where(k => Want(k.Split)).Select(k => k.Id));

        LiveSplitClient Ls()
        {
            if (ls != null) return ls;
            ls = new LiveSplitClient { Tag = Tag, Log = Kit.Info };
            ls.Start();
            return ls;
        }

        void SyncLiveSplit()
        {
            bool test = Testing();
            bool on = (test ? TestPort > 0 : liveSplitEntry?.Value ?? false) && !clock.Practice;   // practice runs send LiveSplit nothing
            if (!on && ls == null) return;
            var c = Ls();
            c.Port = test ? TestPort : portEntry?.Value ?? 16834;
            // turned on in the middle of a run: LiveSplit hears of the run it missed the start of
            if (on && !c.Enabled && clock.Running && IsCurrent) c.Resume(clock.Seconds, counting);
            c.Enabled = on;
        }

        // --- the run's seed ------------------------------------------------------------

        static string PathFor(SeedInfo s, string file) => s?.Dir == null ? null : Path.Combine(s.Dir, file);
        string Describe(SeedInfo s) => Lib()?.Describe(s) ?? s?.SeedText ?? "none";

        void Follow(SeedInfo s)
        {
            if (s?.Id == clockSeed) return;
            Save(force: true);
            clockSeed = s?.Id;
            titleCounts = dirty = freshRun = false;
            clock = new RunClock();
            race = null;
            corner = null;
            var path = PathFor(s, FileName);
            try { if (path != null && File.Exists(path)) clock = RunClock.FromJson(File.ReadAllText(path)); }
            catch (Exception e) { Hooks.WarnOnce("timer-read", e); }
            LoadRace(s);
            seen.Clear(); seenReady = false;
        }

        void Save(bool force = false)
        {
            if (!dirty || clockSeed == null || Testing()) return;   // test runs never write the player's files
            if (!force && Time.unscaledTime < nextSave) return;
            nextSave = Time.unscaledTime + 10;
            try
            {
                var s = Seed();
                if (s?.Id != clockSeed) return;
                var path = PathFor(s, FileName);
                if (path == null) return;
                var tmp = path + ".tmp";
                File.WriteAllText(tmp, clock.ToJson());
                File.Copy(tmp, path, true);
                File.Delete(tmp);
                dirty = false;
            }
            catch (Exception e) { Hooks.WarnOnce("timer-save", e); }
        }

        // --- events ----------------------------------------------------------------------

        // for a mod with no better way to tell: any title entry was picked (TitleMenuEntry.Chosen); then WatchTitle every frame
        bool newGameChosen, wasOnTitle;
        public void Chosen(Last.Defaine.TitleCommandId id) => newGameChosen = id == Last.Defaine.TitleCommandId.NewGame;

        public void WatchTitle(bool onTitle)
        {
            if (wasOnTitle && !onTitle)
            {
                if (newGameChosen) Lib()?.Runs.NewGame(Seed());
                LeftTitle(newGameChosen);
            }
            if (onTitle && !wasOnTitle) newGameChosen = false;
            wasOnTitle = onTitle;
        }

        // the title was left, by a New Game or a loaded save
        public void LeftTitle(bool newGame)
        {
            var s = Seed();
            if (!On() || s == null) { inGame = false; return; }
            Follow(s);
            inGame = true;
            titleCounts = false;
            seen.Clear(); seenReady = false;
            SyncLiveSplit();
            if (newGame)
            {
                clock.Start();
                freshRun = true;
                dirty = true;
                corner = null;
                Save(force: true);
                Kit.Info($"{Tag} timer: a new run on seed {Describe(s)} (run {clock.Runs})");
                ls?.NewRun(0, false);
            }
            else if (clock.Running)
            {
                Kit.Info($"{Tag} timer: the run carries on at {RunClock.Format(clock.Seconds)}");
                ls?.Resume(clock.Seconds, false);
            }
            counting = false;
        }

        // the last split's name for a run that ended that way
        public string NameOfEnd(string end) => EndNames?.Invoke(end ?? "") ?? EndName;

        // the game is over (end: how, for a mod whose runs can end in more than one way; at: when it was won, if the mod
        // knows an earlier moment than now)
        public void Finish(string end = "", double? at = null)
        {
            if (!On() || Seed() is not SeedInfo s) return;
            Follow(s);
            try { PollSplits(); } catch (Exception) { }   // the last second's splits into the record first
            if (!clock.Finish(NameOfEnd(end), end, at)) return;
            Lib()?.Runs.Finish(s, clock.Practice ? 0 : clock.Final);
            dirty = true;
            Save(force: true);
            if (!clock.Practice) ls?.Final(clock.Final);
            WriteSummary();
            SaveRun();
            bool best = !clock.Practice && Math.Abs(clock.Best - clock.Final) < 1e-6 && clock.Runs > 1;
            Kit.Info($"{Tag} timer: final time {RunClock.Format(clock.Final)} (best {RunClock.Format(clock.Best)})");
            var gap = Racing ? race.Gap(clock, SplitKinds()) : null;
            Toast($"Final time: {RunClock.Format(clock.Final)}" + (clock.Practice ? "  (practice)" : best ? "  (best on this seed)" : "") +
                  (gap is double g ? $"  {RunRace.Describe(g)}{(Math.Abs(g) < 0.05 ? " with" : g < 0 ? " of" : "")} {race.Label}" : "") + "   Track > Summary");
        }

        void Split(string key, string name)
        {
            if (!clock.AddSplit(key, name)) return;
            dirty = true;
            Save(force: true);
            Kit.Info($"{Tag} timer: split {name} at {RunClock.Format(clock.Seconds)}");
            if (!clock.Practice) ls?.Split(clock.Seconds);
        }

        // --- every frame -------------------------------------------------------------------

        public void Update(bool onTitle)
        {
            if (!On()) return;
            double dt = Time.unscaledDeltaTime;
            if (onTitle)
            {
                if (inGame) { inGame = false; titleCounts = clock.Running; Save(force: true); }
                // A live seed change must switch the timer and summary before the player leaves the title.
                Follow(Seed());
            }
            bool loading = false;
            string state = onTitle ? "Title" : clock.Running || Testing() ? StateName(out loading) : "";
            bool count = clock.Running && IsCurrent && (onTitle ? titleCounts && !ScreenOpen() : inGame && !loading);
            if (Testing()) { StateSeconds.TryGetValue(state, out var sec); StateSeconds[state] = sec + dt; }
            if (state != lastState)
            {
                if (state == "Battle" && clock.Running && inGame) { clock.AddBattle(); dirty = true; unitDead.Clear(); }
                lastState = state;
            }
            if (state == "Battle" && clock.Running && Time.unscaledTime >= nextDeathCheck)
            {
                nextDeathCheck = Time.unscaledTime + 0.25f;
                CountDeaths();
            }
            clock.Tick(dt, count);
            if (count) dirty = true;
            if (count != counting)
            {
                counting = count;
                if (clock.Running) ls?.Counting(count, clock.Seconds);
            }
            if (Show && (inGame || onTitle && clock.Started)) KeepDrawing();
            if (Time.unscaledTime >= nextPoll)
            {
                nextPoll = Time.unscaledTime + 1;
                SyncLiveSplit();
                if (inGame && !loading) PollSplits();
                Save();
            }
        }

        public static string MainState() => StateName(out _);

        // the main game's scene state; Init, ChangeMap and FieldReady are loads (a map, a save: FieldReady is the new
        // map's setup before the player moves, 0.8 s on the PC, longer on slower machines), GotoTitle the way out
        static string StateName(out bool loading)
        {
            loading = false;
            try
            {
                if (FieldMaps.MainGameState is not SubSceneManagerMainGame.State st) { loading = true; return "None"; }
                loading = st == SubSceneManagerMainGame.State.Init || st == SubSceneManagerMainGame.State.ChangeMap ||
                          st == SubSceneManagerMainGame.State.FieldReady || st == SubSceneManagerMainGame.State.GotoTitle;
                return st.ToString();
            }
            catch (Exception) { loading = true; return "Error"; }
        }

        // what was done since the last poll (what was done when the session's polling began never splits: a save loaded
        // from before this version, say)
        void PollSplits()
        {
            if (!clock.Running || !IsCurrent) return;
            List<RunDone> done;
            try { done = Done(); }
            catch (Exception e) { Hooks.WarnOnce("timer-poll", e); return; }
            if (done == null) return;
            if (!seenReady)
            {
                // a New Game's first poll: what the seed starts with goes into the record (no splits); a loaded
                // save's already-done ones neither split nor go into the record
                foreach (var d in done)
                {
                    seen.Add(d.Kind + ":" + d.Key);
                    if (freshRun && Kinds.Any(k => k.Id == d.Kind && k.AtStart) && clock.AddEvent(d.Kind, d.Key, d.Name, atStart: true)) dirty = true;
                }
                freshRun = false;
                seenReady = true;
                return;
            }
            foreach (var d in done)
            {
                if (!seen.Add(d.Kind + ":" + d.Key)) continue;
                if (clock.AddEvent(d.Kind, d.Key, d.Name)) { dirty = true; nextCorner = 0; }
                if (Kinds.FirstOrDefault(k => k.Id == d.Kind) is RunKind kind && Want(kind.Split)) Split(d.Kind + ":" + d.Key, d.Name);
            }
        }

        // the mod saw something done just now: no waiting for the next poll
        public void PollNow() { nextPoll = 0; }

        // party KOs: a party member going from standing to down in a battle (one already down when the battle
        // starts doesn't count)
        void CountDeaths()
        {
            try
            {
                var units = Last.Battle.BattlePlugManager.Instance()?.GetPlayerUnits();
                if (units == null) return;
                for (int i = 0; i < units.Count; i++)
                {
                    var u = units[i];
                    if (u == null) continue;
                    bool dead = (u.BattleUnitDataInfo?.Parameter?.CurrentHP ?? 1) <= 0;
                    if (unitDead.TryGetValue(i, out var was) && !was && dead) { clock.AddDeath(); dirty = true; }
                    unitDead[i] = dead;
                }
            }
            catch (Exception e) { Hooks.WarnOnce("timer-deaths", e); }
        }

        // the corner's line (the mod's screen draws it), null when nothing shows
        public string CornerText()
        {
            if (!Show || !clock.Started || !IsCurrent) return null;
            var p = clock.Practice ? "  practice" : "";
            return clock.Finished ? RunClock.Format(clock.Final) + "  final" + p : RunClock.Format(clock.Seconds) + p;
        }

        // --- the race: a friend's finished run on this seed (Track > Race) --------------------

        RunRace race;
        public RunRace Race => race;
        public bool Racing => race != null && clock.Started && !clock.Practice && IsCurrent;

        void LoadRace(SeedInfo s)
        {
            var path = PathFor(s, RaceFile);
            try
            {
                if (path == null || Testing() || !File.Exists(path)) return;
                var run = RunFile.ReadFile(path, out var error);
                error ??= Refuse(run, s);
                if (error == null) race = new RunRace(run);
                else Kit.Warn($"{Tag} race: {path}: {error}");
            }
            catch (Exception e) { Hooks.WarnOnce("timer-race", e); }
        }

        // why a run can't be raced on the seed in play (null: it can)
        public string Refuse(RunFile run) => Seed() is SeedInfo s ? Refuse(run, s) : "Make a seed first.";
        string Refuse(RunFile run, SeedInfo s) => run.Refuse(ModId, s.SeedText, s.Flags, s.Hash, PlainFlags);

        // race this run from now on, on this seed (null: no race): what went wrong, or null
        public string SetRace(RunFile run, string label = null)
        {
            var s = Seed();
            if (run != null && Refuse(run) is string why) return why;
            Follow(s);
            race = run == null ? null : new RunRace(run, label);
            corner = null;
            nextCorner = 0;
            Kit.Info($"{Tag} race: {(run == null ? "none" : $"against {race.Label}, {RunClock.Format(run.Final)}")}");
            if (Testing()) return null;
            var path = PathFor(s, RaceFile);
            try
            {
                if (run != null) File.WriteAllText(path, run.Write(label: true));
                else if (path != null && File.Exists(path)) File.Delete(path);
            }
            catch (Exception e) { Hooks.WarnOnce("timer-race-save", e); return "It couldn't be kept in the seed's folder: it's on until you quit the game."; }
            return null;
        }

        // the second corner line while racing: the gap at the last split (it grows once their next split's time has
        // passed), or the time of their first split; Sign below zero: ahead
        public (string Text, int Sign)? CornerRace()
        {
            if (!Racing || !Show) return null;
            if (corner != null && Time.unscaledTime < nextCorner) return corner;
            nextCorner = Time.unscaledTime + 0.1f;
            var kinds = SplitKinds();
            var gap = race.Gap(clock, kinds);
            corner = gap is double g ? (RunRace.Describe(g), Math.Abs(g) < 0.05 ? 0 : Math.Sign(g))
                                     : ("to beat: " + RunClock.Format(race.Next(clock, kinds).Time, false), 0);
            return corner;
        }
        (string, int)? corner;
        float nextCorner;

        // this seed's finished run as a file to send (null: it isn't finished, or it was a practice run)
        public RunFile MyRun()
        {
            var s = Seed();
            return s == null || !IsCurrent ? null : RunFile.From(clock, ModId, Version, s.SeedText, s.Flags, s.Hash);
        }

        public string Races => Testing() ? TestRacesDir : RacesDir();
        public string SaveRun() => SaveRun(out _);

        // into the races folder: its path, or null and why not
        public string SaveRun(out string error)
        {
            error = null;
            var run = MyRun();
            if (run == null) { error = "Only a finished run can be saved."; return null; }
            try
            {
                var dir = Races;
                if (dir == null) { error = "No folder for it."; return null; }
                Directory.CreateDirectory(dir);
                var path = Path.Combine(dir, RunFile.FileName(FileId, run.Seed, run.Final));
                File.WriteAllText(path, run.Write());
                Kit.Info($"{Tag} race: this run saved for friends: {path}");
                return path;
            }
            catch (Exception e) { Hooks.WarnOnce("timer-run-save", e); error = "It couldn't be saved: " + e.Message; return null; }
        }

        public sealed class FoundRun
        {
            public string Path = "", Label = "";
            public RunFile Run;
            public string Error;     // why it can't be raced
            public DateTime Changed;
            public long Size;
        }

        const int MostFiles = 40;    // the newest
        readonly Dictionary<string, FoundRun> found = new Dictionary<string, FoundRun>(StringComparer.OrdinalIgnoreCase);
        List<FoundRun> foundList = new List<FoundRun>();
        float nextLook;
        string foundFor;

        // the run files the player has: the races folder's, and those just downloaded (Downloads, Desktop)
        public List<FoundRun> FindRuns()
        {
            var s = Seed();
            if (Time.unscaledTime < nextLook && foundFor == s?.Id) return foundList;
            nextLook = Time.unscaledTime + 2;
            if (foundFor != s?.Id) found.Clear();
            foundFor = s?.Id;
            var dirs = new List<string>();
            try
            {
                if (Races is string own) dirs.Add(own);
                var home = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
                if (!string.IsNullOrEmpty(home) && !Testing()) { dirs.Add(Path.Combine(home, "Downloads")); dirs.Add(Path.Combine(home, "Desktop")); }
            }
            catch (Exception) { }
            var files = new List<FileInfo>();
            foreach (var d in dirs)
                try { if (Directory.Exists(d)) files.AddRange(new DirectoryInfo(d).GetFiles("*" + RunFile.Extension)); }
                catch (Exception) { }
            var list = new List<FoundRun>();
            foreach (var f in files.OrderByDescending(f => f.LastWriteTimeUtc).Take(MostFiles))
            {
                try
                {
                    if (!found.TryGetValue(f.FullName, out var had) || had.Changed != f.LastWriteTimeUtc || had.Size != f.Length)
                    {
                        had = new FoundRun { Path = f.FullName, Label = RunFile.LabelFor(f.Name), Changed = f.LastWriteTimeUtc, Size = f.Length };
                        had.Run = RunFile.ReadFile(f.FullName, out had.Error);
                        if (had.Run != null) had.Error = Refuse(had.Run);
                        found[f.FullName] = had;
                    }
                    list.Add(had);
                }
                catch (Exception) { }
            }
            return foundList = list;
        }

        // --- the end-of-run summary (Track > Summary) and practice mode ----------------------

        public string SummaryText(int maxChars = 0)
        {
            var s = Seed();
            var seedLine = s == null ? "No seed" : $"Seed {s.SeedText}  hash {s.Hash}" + (string.IsNullOrEmpty(s.Preset) ? "" : $"  preset {s.Preset}");
            var text = clock.Summary(Title, seedLine, maxChars, Kinds.Select(k => (k.Id, k.Heading)),
                                     Racing ? race.Summary(clock, SplitKinds(), NameOfEnd(clock.End)) : null);
            if (maxChars <= 0 && s != null) text += "\nFlags: " + s.Flags + "\n";
            return text;
        }

        public string SummaryPath => PathFor(Seed(), SummaryFile);

        void WriteSummary()
        {
            if (Testing()) return;   // test runs never write the player's files
            try { if (SummaryPath is string path) File.WriteAllText(path, SummaryText()); }
            catch (Exception e) { Hooks.WarnOnce("timer-summary", e); }
        }

        // the seed's own secrets may show now: this run is over
        public bool SpoilersOpen => clock.Finished && IsCurrent;

        // practice mode turned on: this run is a practice one from here on (LiveSplit gets nothing more)
        public void SetPractice()
        {
            if (clock.Practice) return;
            clock.Practice = true;
            dirty = true;
            ls?.Idle();
            SyncLiveSplit();
            Save(force: true);
            Kit.Info($"{Tag} timer: practice mode on: this run is a practice run");
        }

        // --- the Timer page's options ------------------------------------------------------

        public void ToggleShow() { if (showEntry != null) showEntry.Value = !showEntry.Value; }
        public void ToggleLiveSplit() { if (liveSplitEntry != null) { liveSplitEntry.Value = !liveSplitEntry.Value; SyncLiveSplit(); } }
        public bool LiveSplitOn => liveSplitEntry?.Value ?? false;
        public int Port => portEntry?.Value ?? 16834;

        public string SplitsLabel => Splits.Replace(",", " + ").Replace(EndChoice, EndChoiceLabel);

        public void StepSplits(int dir)
        {
            if (splitsEntry == null || SplitChoices.Length == 0) return;
            int i = Array.FindIndex(SplitChoices, c => c.Equals(splitsEntry.Value, StringComparison.OrdinalIgnoreCase));
            i = ((i < 0 ? 0 : i) + dir + SplitChoices.Length) % SplitChoices.Length;
            splitsEntry.Value = SplitChoices[i];
            nextCorner = 0;
        }

        // --- tests --------------------------------------------------------------------------

        public string Report() =>
            $"seed {clockSeed ?? "none"}, started {clock.Started}, finished {clock.Finished}, {RunClock.Format(clock.Seconds)}, " +
            $"splits {clock.Splits.Count} ({string.Join("; ", clock.Splits.Select(x => $"{x.Name} {RunClock.Format(x.Time)}"))}), " +
            $"livesplit {LiveSplitStatus}; states {string.Join(", ", StateSeconds.Select(kv => $"{kv.Key} {kv.Value:0.0}"))}";

        public void TestBattle() { clock.AddBattle(); clock.AddDeath(); }
        public void TestSplit() => Split("test:1", "Test split");
    }
}
