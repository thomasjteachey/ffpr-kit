using System;
using System.Collections.Generic;
using System.IO;
using System.IO.Compression;
using System.Text;

namespace PrKit
{
    // One file of a bug report's zip: text made for it, or a file on disk copied in (only ever read).
    public sealed class BundleItem
    {
        public string Name;           // its path inside the zip
        public string Text;           // its content, or
        public string Path;           // the file to copy
        public long TailBytes;        // > 0: only the file's end, from the start of a line (a log)
        public long MaxBytes = BugReportBundle.MaxFileBytes;   // a larger file is left out and noted

        public static BundleItem OfText(string name, string text) => new BundleItem { Name = name, Text = text ?? "" };
        public static BundleItem OfFile(string name, string path, long maxBytes = BugReportBundle.MaxFileBytes) =>
            new BundleItem { Name = name, Path = path, MaxBytes = maxBytes };
        public static BundleItem OfTail(string name, string path, long tailBytes) =>
            new BundleItem { Name = name, Path = path, TailBytes = tailBytes };
    }

    // The bug report zip's game-free parts (BugReport.cs gathers what goes in): which files, under which names, and
    // the writing. Sources are opened for reading only and shared with their writers; nothing is sent anywhere.
    public static class BugReportBundle
    {
        public const long MaxFileBytes = 8L * 1024 * 1024;
        public const int MaxFiles = 64;
        public const string NotesName = "bundle-notes.txt";

        // "20261223-153012.zip", or "...-2.zip" when a report of that second exists
        public static string FileName(DateTime now, Func<string, bool> exists)
        {
            string stamp = now.ToString("yyyyMMdd-HHmmss", System.Globalization.CultureInfo.InvariantCulture);
            string name = stamp + ".zip";
            for (int n = 2; exists != null && exists(name) && n < 1000; n++) name = $"{stamp}-{n}.zip";
            return name;
        }

        // A path inside the zip: forward slashes, no drive, no "..", nothing a file system refuses. Null: no name left.
        public static string SafeName(string name)
        {
            if (string.IsNullOrWhiteSpace(name)) return null;
            var parts = new List<string>();
            foreach (var raw in name.Replace('\\', '/').Split('/'))
            {
                var part = new StringBuilder();
                foreach (char c in raw.Trim())
                    part.Append(c < ' ' || "<>:\"|?*".IndexOf(c) >= 0 ? '_' : c);
                string clean = part.ToString().Trim().TrimEnd('.');
                if (clean.Length == 0 || clean == "..") continue;
                parts.Add(clean);
            }
            return parts.Count == 0 ? null : string.Join("/", parts);
        }

        // The zip's entries, in order: names made safe, a repeated name numbered ("save (2).sav"), entries with no
        // name or no source dropped, at most MaxFiles. Each thing left out gets a line in `notes`.
        public static List<BundleItem> Plan(IEnumerable<BundleItem> items, List<string> notes = null)
        {
            var plan = new List<BundleItem>();
            var used = new HashSet<string>(StringComparer.OrdinalIgnoreCase) { NotesName };
            if (items == null) return plan;
            foreach (var item in items)
            {
                if (item == null) continue;
                string name = SafeName(item.Name);
                if (name == null) { notes?.Add($"left out: an entry with no usable name ({item.Name})"); continue; }
                if (item.Text == null && string.IsNullOrEmpty(item.Path)) { notes?.Add($"left out: {name} (no source)"); continue; }
                if (plan.Count >= MaxFiles) { notes?.Add($"left out: {name} (more than {MaxFiles} files)"); continue; }
                string unique = name;
                for (int n = 2; !used.Add(unique); n++)
                {
                    int dot = name.LastIndexOf('.'), slash = name.LastIndexOf('/');
                    unique = dot > slash + 1 ? $"{name.Substring(0, dot)} ({n}){name.Substring(dot)}" : $"{name} ({n})";
                }
                plan.Add(new BundleItem { Name = unique, Text = item.Text, Path = item.Path, TailBytes = item.TailBytes, MaxBytes = item.MaxBytes });
            }
            return plan;
        }

        // The last `bytes` of a stream, from the start of the first whole line in them.
        public static byte[] Tail(Stream stream, long bytes)
        {
            long length = stream.Length, from = Math.Max(0, length - Math.Max(0, bytes));
            stream.Seek(from, SeekOrigin.Begin);
            var data = new byte[length - from];
            int read = 0;
            while (read < data.Length)
            {
                int n = stream.Read(data, read, data.Length - read);
                if (n <= 0) break;
                read += n;
            }
            int start = 0;
            if (from > 0)
            {
                int newline = Array.IndexOf(data, (byte)'\n', 0, read);
                if (newline >= 0 && newline + 1 < read) start = newline + 1;
            }
            var tail = new byte[read - start];
            Array.Copy(data, start, tail, 0, tail.Length);
            return tail;
        }

        // Writes the zip (to a .tmp beside it, renamed when complete) and returns the names written. A source that
        // can't be read, or is larger than its limit, is left out with a line in the zip's bundle-notes.txt.
        public static List<string> Write(string zipPath, IReadOnlyList<BundleItem> plan, List<string> notes = null)
        {
            notes ??= new List<string>();
            var written = new List<string>();
            string tmp = zipPath + ".tmp";
            Directory.CreateDirectory(System.IO.Path.GetDirectoryName(System.IO.Path.GetFullPath(zipPath)));
            try
            {
                using (var file = new FileStream(tmp, FileMode.Create, FileAccess.Write, FileShare.None))
                using (var zip = new ZipArchive(file, ZipArchiveMode.Create))
                {
                    foreach (var item in plan)
                    {
                        try
                        {
                            byte[] data = Read(item, notes);
                            if (data == null) continue;
                            Entry(zip, item.Name, data);
                            written.Add(item.Name);
                        }
                        catch (Exception e) { notes.Add($"left out: {item.Name} ({e.GetType().Name}: {e.Message})"); }
                    }
                    if (notes.Count > 0)
                    {
                        Entry(zip, NotesName, Encoding.UTF8.GetBytes(string.Join("\r\n", notes) + "\r\n"));
                        written.Add(NotesName);
                    }
                }
                if (File.Exists(zipPath)) File.Delete(zipPath);
                File.Move(tmp, zipPath);
            }
            catch
            {
                try { if (File.Exists(tmp)) File.Delete(tmp); } catch (Exception) { }
                throw;
            }
            return written;
        }

        static byte[] Read(BundleItem item, List<string> notes)
        {
            if (item.Text != null) return Encoding.UTF8.GetBytes(item.Text);
            if (!File.Exists(item.Path)) { notes.Add($"left out: {item.Name} (no such file)"); return null; }
            // read only, and shared with whoever has it open (BepInEx keeps its log open; the game its saves)
            using var source = new FileStream(item.Path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete);
            if (item.TailBytes > 0) return Tail(source, item.TailBytes);
            if (source.Length > item.MaxBytes)
            {
                notes.Add($"left out: {item.Name} ({source.Length} bytes, over the {item.MaxBytes} limit)");
                return null;
            }
            return Tail(source, source.Length);
        }

        static void Entry(ZipArchive zip, string name, byte[] data)
        {
            var entry = zip.CreateEntry(name, CompressionLevel.Fastest);
            using var stream = entry.Open();
            stream.Write(data, 0, data.Length);
        }
    }
}
