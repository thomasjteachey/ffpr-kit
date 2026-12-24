using System;
using System.Collections.Generic;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Text;
using BepInEx.Configuration;
using PrKit;

// PrKit/BattleLedgerRows.cs and BugReportBundle.cs: the battle ledger's and the bug report's game-free parts.
static class LedgerChecks
{
    static void Eq<T>(T want, T got, string what)
    {
        if (!EqualityComparer<T>.Default.Equals(want, got)) throw new Exception($"{what}: want {want}, got {got}");
    }

    static LedgerEntry Row(string text) => new LedgerEntry { Kind = "hit", Text = text, Time = new DateTime(2026, 12, 23, 15, 30, 12, 345) };

    public static void Ring()
    {
        var ring = new LedgerRing(3);
        Eq(0, ring.Count, "empty");
        Eq(null, ring.Last, "no last row");
        Eq(0, ring.Snapshot().Length, "an empty snapshot");
        for (int i = 1; i <= 2; i++) ring.Add(Row("r" + i));
        Eq("r1 r2", string.Join(" ", ring.Snapshot().Select(e => e.Text)), "under capacity: all, oldest first");
        for (int i = 3; i <= 5; i++) ring.Add(Row("r" + i));
        Eq(3, ring.Count, "at capacity");
        Eq(5L, ring.Total, "rows ever added");
        Eq("r3 r4 r5", string.Join(" ", ring.Snapshot().Select(e => e.Text)), "the newest three, oldest first");
        Eq("3 4 5", string.Join(" ", ring.Snapshot().Select(e => e.Seq)), "rows are numbered over the session");
        Eq("r4 r5", string.Join(" ", ring.Snapshot(2).Select(e => e.Text)), "the newest two");
        Eq(0, ring.Snapshot(0).Length, "none asked");
        Eq("r5", ring.Last.Text, "the last row");
        Eq("r5", string.Join(" ", ring.Since(4).Select(e => e.Text)), "rows after number 4");
        Eq("r3 r4 r5", string.Join(" ", ring.Since(0).Select(e => e.Text)), "rows after a number the ring dropped");
        Eq(0, ring.Since(5).Length, "nothing new");
        Eq(0, ring.Since(99).Length, "a number from the future");
        for (int i = 6; i <= 11; i++) ring.Add(Row("r" + i));   // wraps twice
        Eq("r9 r10 r11", string.Join(" ", ring.Snapshot().Select(e => e.Text)), "after wrapping");
        ring.Clear();
        Eq(0, ring.Count, "cleared");
        Eq(11L, ring.Total, "the count of rows ever added survives a clear");
        Eq(12L, ring.Add(Row("r12")).Seq, "numbering goes on");
        try { new LedgerRing(0); throw new Exception("a ring of no rows was accepted"); }
        catch (ArgumentOutOfRangeException) { }
    }

    public static void Csv()
    {
        Eq("", LedgerCsv.Escape(null), "null");
        Eq("Terra", LedgerCsv.Escape("Terra"), "plain text");
        Eq("\"a,b\"", LedgerCsv.Escape("a,b"), "a comma");
        Eq("\"say \"\"hi\"\"\"", LedgerCsv.Escape("say \"hi\""), "quotes doubled");
        Eq("\"two\nlines\"", LedgerCsv.Escape("two\nlines"), "a line break");
        Eq("\" padded \"", LedgerCsv.Escape(" padded "), "outer spaces kept");
        Eq("'=1+1", LedgerCsv.Escape("=1+1"), "a formula from a player's text is text");
        Eq("'-Bob", LedgerCsv.Escape("-Bob"), "a leading minus in text");
        Eq("\"'@a,b\"", LedgerCsv.Escape("@a,b"), "both rules");
        Eq("-12", LedgerCsv.Escape("-12", text: false), "a number keeps its sign");

        int fixedColumns = LedgerCsv.FixedColumns.Length;
        Eq(fixedColumns + 1, LedgerCsv.Header().Split(',').Length, "header: the fixed columns and notes");
        Eq(true, LedgerCsv.Header().StartsWith("seq,time,frame,battle,party,kind,"), "header order");
        Eq(true, LedgerCsv.Header(new[] { "bnw_factor" }).EndsWith(",text,bnw_factor,notes"), "a mod's column sits before notes");
        Eq(fixedColumns, LedgerCsv.FixedColumns.Distinct().Count(), "no column twice");

        var empty = new LedgerEntry { Kind = "hit", Time = new DateTime(2026, 12, 23, 15, 30, 12, 345) };
        var cells = LedgerCsv.Row(empty).Split(',');
        Eq(fixedColumns + 1, cells.Length, "a row has a cell per column");
        Eq("2026-12-23T15:30:12.345", cells[1], "time");
        Eq("", cells[Array.IndexOf(LedgerCsv.FixedColumns, "value")], "a number the game didn't give is an empty cell");
        Eq("", cells[Array.IndexOf(LedgerCsv.FixedColumns, "party")], "no party: empty, not 0");

        var hit = new LedgerEntry
        {
            Kind = "hit", Time = empty.Time, Frame = 900, Battle = 2, Party = 37, Source = "function",
            AtkSide = "P", AtkId = 1, Atk = "Terra, the \"Esper\"", Command = 2, Ability = 81, Power = 21, Accuracy = 100, Hits = 1,
            TgtSide = "E", TgtId = 12, TgtSlot = 0, Tgt = "Guard", Result = "crit", HitType = "Critical", Value = -340, ValueKind = "hp",
            HpBefore = 500, HpAfter = 160, HpMax = 500, StAdded = "Poison Sleep", Flags = "counter",
        };
        hit.Note("bnw_factor", "1.5");
        hit.Note("native", "227");
        hit.Note("why", "a, b");
        string line = LedgerCsv.Row(hit, new[] { "bnw_factor", "unused" });
        var parsed = Parse(line);
        Eq(fixedColumns + 3, parsed.Count, "fixed columns, two declared, notes");
        string Cell(string column) => parsed[Array.IndexOf(LedgerCsv.FixedColumns, column)];
        Eq("Terra, the \"Esper\"", Cell("atk"), "a name with a comma and quotes survives");
        Eq("-340", Cell("value"), "the value");
        Eq("21", Cell("power"), "the ability's power");
        Eq("100", Cell("accuracy"), "its accuracy");
        Eq("500", Cell("tgt_hp_before"), "HP before");
        Eq("160", Cell("tgt_hp_after"), "HP after");
        Eq("Poison Sleep", Cell("st_added"), "statuses added");
        Eq("crit", Cell("result"), "the result");
        Eq("1.5", parsed[fixedColumns], "the declared column's note");
        Eq("", parsed[fixedColumns + 1], "a declared column this row has no note for");
        Eq("native=227; why=a, b", parsed[fixedColumns + 2], "the other notes share the notes cell");

        string text = LedgerCsv.Text(new[] { empty, hit }, new[] { "bnw_factor" });
        var lines = text.Split(new[] { "\r\n" }, StringSplitOptions.None);
        Eq(4, lines.Length, "a header, two rows, a final line break");
        Eq(LedgerCsv.Header(new[] { "bnw_factor" }), lines[0], "the header comes first");
        Eq("", lines[3], "ends with a line break");
    }

    // one CSV line into its cells (RFC 4180 quoting)
    static List<string> Parse(string line)
    {
        var cells = new List<string>();
        var cell = new StringBuilder();
        bool quoted = false;
        for (int i = 0; i < line.Length; i++)
        {
            char c = line[i];
            if (quoted)
            {
                if (c == '"' && i + 1 < line.Length && line[i + 1] == '"') { cell.Append('"'); i++; }
                else if (c == '"') quoted = false;
                else cell.Append(c);
            }
            else if (c == '"') quoted = true;
            else if (c == ',') { cells.Add(cell.ToString()); cell.Clear(); }
            else cell.Append(c);
        }
        cells.Add(cell.ToString());
        return cells;
    }

    public static void BundlePlan()
    {
        var now = new DateTime(2026, 12, 23, 15, 30, 12);
        Eq("20261223-153012.zip", BugReportBundle.FileName(now, _ => false), "the zip's name is the time");
        var taken = new HashSet<string> { "20261223-153012.zip", "20261223-153012-2.zip" };
        Eq("20261223-153012-3.zip", BugReportBundle.FileName(now, taken.Contains), "a third report in one second");
        Eq("20261223-153012.zip", BugReportBundle.FileName(now, null), "no folder to check");

        Eq("saves/slot3/abc=+x", BugReportBundle.SafeName("saves\\slot3\\abc=+x"), "backslashes; a save's hashed name kept");
        Eq("etc/passwd", BugReportBundle.SafeName("../../etc/passwd"), "no way out of the zip");
        Eq("C_/x.txt", BugReportBundle.SafeName("C:\\x.txt"), "no drive");
        Eq("a/b", BugReportBundle.SafeName("/a//b/"), "empty parts dropped");
        Eq("w_h_o_.txt", BugReportBundle.SafeName("w<h>o?.txt"), "characters a file system refuses");
        Eq(null, BugReportBundle.SafeName("  "), "no name");
        Eq(null, BugReportBundle.SafeName("../.."), "nothing left");

        var notes = new List<string>();
        var plan = BugReportBundle.Plan(new[]
        {
            BundleItem.OfText("report.json", "{}"),
            BundleItem.OfText("ledger.csv", "seq"),
            BundleItem.OfTail("LogOutput.tail.log", "C:/game/BepInEx/LogOutput.log", 1000),
            BundleItem.OfFile("saves/slot3/HASH", "C:/saves/HASH"),
            BundleItem.OfFile("saves/slot3/HASH", "C:/saves/Mod/HASH"),
            BundleItem.OfFile("saves\\sidecars\\Mod_seed_3.txt", "C:/saves/Mod_seed_3.txt"),
            BundleItem.OfFile("saves/sidecars/mod_SEED_3.txt", "C:/saves/x.txt"),
            BundleItem.OfFile("../..", "C:/saves/y"),
            new BundleItem { Name = "nothing.txt" },
            null,
            BundleItem.OfText(BugReportBundle.NotesName, "a mod's own file of that name"),
        }, notes);
        Eq("report.json|ledger.csv|LogOutput.tail.log|saves/slot3/HASH|saves/slot3/HASH (2)|saves/sidecars/Mod_seed_3.txt|" +
           "saves/sidecars/mod_SEED_3 (2).txt|bundle-notes (2).txt",
           string.Join("|", plan.Select(i => i.Name)), "the zip's file list");
        Eq(2, notes.Count, "two entries left out, each with a note: " + string.Join(" / ", notes));
        Eq(1000L, plan[2].TailBytes, "the log is a tail");
        Eq("C:/saves/Mod/HASH", plan[4].Path, "a repeated name keeps its own source");

        var many = Enumerable.Range(0, BugReportBundle.MaxFiles + 5).Select(i => BundleItem.OfText($"f{i}.txt", "x")).ToList();
        notes.Clear();
        Eq(BugReportBundle.MaxFiles, BugReportBundle.Plan(many, notes).Count, "no more than MaxFiles");
        Eq(5, notes.Count, "the rest noted");
        Eq(0, BugReportBundle.Plan(null).Count, "nothing to plan");

        byte[] log = Encoding.UTF8.GetBytes("line one\nline two\nline three\n");
        Eq("line three\n", Encoding.UTF8.GetString(BugReportBundle.Tail(new MemoryStream(log), 13)), "a tail starts at a whole line");
        Eq("line one\nline two\nline three\n", Encoding.UTF8.GetString(BugReportBundle.Tail(new MemoryStream(log), 5000)), "a short log whole");
        Eq("ne three\n", Encoding.UTF8.GetString(BugReportBundle.Tail(new MemoryStream(Encoding.UTF8.GetBytes("one long line three\n")), 9)),
            "one long line: its end");
        Eq(0, BugReportBundle.Tail(new MemoryStream(new byte[0]), 100).Length, "an empty log");
    }

    public static void BundleZip()
    {
        string dir = Path.Combine(Path.GetTempPath(), $"prkit_bugreport_{Guid.NewGuid():N}");
        Directory.CreateDirectory(dir);
        try
        {
            string save = Path.Combine(dir, "save.bin"), log = Path.Combine(dir, "LogOutput.log"), big = Path.Combine(dir, "big.bin");
            var saveBytes = Enumerable.Range(0, 3000).Select(i => (byte)(i * 7)).ToArray();
            File.WriteAllBytes(save, saveBytes);
            File.WriteAllText(log, string.Join("\n", Enumerable.Range(1, 400).Select(i => $"[Info] line {i}")) + "\n");
            File.WriteAllBytes(big, new byte[5000]);
            var saveTime = File.GetLastWriteTimeUtc(save);
            string zipPath = Path.Combine(dir, "reports", "20261223-153012.zip");
            var notes = new List<string>();
            var plan = BugReportBundle.Plan(new[]
            {
                BundleItem.OfText("report.json", "{\"format\": 1}"),
                BundleItem.OfText("ledger.csv", LedgerCsv.Text(new[] { Row("a"), Row("b") })),
                BundleItem.OfTail("LogOutput.tail.log", log, 200),
                BundleItem.OfFile("saves/slot3/save.bin", save),
                BundleItem.OfFile("saves/too-big.bin", big, maxBytes: 1000),
                BundleItem.OfFile("saves/gone.bin", Path.Combine(dir, "gone.bin")),
            }, notes);
            List<string> written;
            // the log is open for writing while the report is made, as BepInEx keeps it
            using (var held = new FileStream(log, FileMode.Open, FileAccess.Write, FileShare.Read))
                written = BugReportBundle.Write(zipPath, plan, notes);
            Eq("report.json|ledger.csv|LogOutput.tail.log|saves/slot3/save.bin|bundle-notes.txt", string.Join("|", written), "files written");
            Eq(false, File.Exists(zipPath + ".tmp"), "no temporary file left");
            using (var zip = ZipFile.OpenRead(zipPath))
            {
                Eq(5, zip.Entries.Count, "entries in the zip");
                string Text(string name)
                {
                    using var reader = new StreamReader(zip.GetEntry(name).Open(), Encoding.UTF8);
                    return reader.ReadToEnd();
                }
                Eq("{\"format\": 1}", Text("report.json"), "report.json");
                Eq(3, Text("ledger.csv").Split(new[] { "\r\n" }, StringSplitOptions.RemoveEmptyEntries).Length, "ledger.csv: header and two rows");
                string tail = Text("LogOutput.tail.log");
                Eq(true, tail.StartsWith("[Info] line ") && tail.EndsWith("[Info] line 400\n") && tail.Length <= 200, "the log's last lines: " + tail.Length);
                using (var copy = new MemoryStream())
                {
                    using (var entry = zip.GetEntry("saves/slot3/save.bin").Open()) entry.CopyTo(copy);
                    Eq(true, copy.ToArray().SequenceEqual(saveBytes), "the save copied byte for byte");
                }
                string left = Text(BugReportBundle.NotesName);
                Eq(true, left.Contains("saves/too-big.bin") && left.Contains("over the 1000 limit"), "a file over its limit is noted: " + left);
                Eq(true, left.Contains("saves/gone.bin (no such file)"), "a missing file is noted");
            }
            Eq(true, File.ReadAllBytes(save).SequenceEqual(saveBytes) && File.GetLastWriteTimeUtc(save) == saveTime, "the save itself is untouched");

            // a folder that can't be made: the failure is the caller's to log, and no half-written zip stays
            string blocked = Path.Combine(save, "sub", "x.zip");   // under a file
            try { BugReportBundle.Write(blocked, plan); throw new Exception("a zip under a file was written"); }
            catch (IOException) { }
            catch (UnauthorizedAccessException) { }
        }
        finally { Directory.Delete(dir, true); }
    }

    public static void Config()
    {
        var cfgPath = Path.Combine(Path.GetTempPath(), $"prkit_ledger_{Guid.NewGuid():N}.cfg");
        try
        {
            var config = new ConfigFile(cfgPath, true);
            BattleLedger.Bind(config);
            BugReport.Bind(config);
            var text = File.ReadAllText(cfgPath);
            foreach (var key in new[] { "BattleLedger = true", "BattleLedgerCsv = false", "BugReportKey = F11" })
                if (!text.Contains(key)) throw new Exception($"config file lacks '{key}'");
            // no plugin started a ledger here: every call is a quiet no-op
            Eq(false, BattleLedger.Running, "no ledger runs");
            Eq(null, BattleLedger.Csv(), "no rows to give");
            Eq(0L, BattleLedger.Total, "no total");
            BattleLedger.Note("key", "value");
            BattleLedger.Record("note", "text", "k", "v");
            Eq(null, BugReport.Create("test"), "no report without a running game");
            BattleLedger.Column("bnw_factor");
            BattleLedger.Column("bnw_factor");
            BattleLedger.Column("value");    // a fixed column's name
            BattleLedger.Column("notes");
            BattleLedger.Column(" ");
            Eq("bnw_factor", string.Join(",", BattleLedger.Columns()), "a mod's column, once; fixed names refused");
            BugReport.AddInfo("seed", () => "abc");
            BugReport.AddFile("seed.json", () => null);
        }
        finally { File.Delete(cfgPath); }
    }
}
