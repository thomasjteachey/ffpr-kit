using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Text;

namespace PrKit.Seeds
{
    // Runs a mod's seed generator (a Python script: the randomizer, then the shared porter) in a
    // background process with no window, and reports its "[tag] ..." progress lines. The game keeps
    // running; the mod's seed library applies the finished seed on the main thread.
    //  Python: config [Generator] Python, else the bundled generator/python/python.exe in the mod's
    //  data folder (its bundle tool), else the project's pr/.venv (a development PC: ProjectDir).
    //  InProcess (2026-11-29): the bundle's python3XX.dll runs the scripts inside the game instead
    //  (EmbeddedPython), so the player zip needs no python.exe; a config Python still runs as a process.
    // A mod's own generator code (2026-11-05), in the kit since 2026-11-20 (other mods use it too).
    public sealed class SeedGenerator
    {
        public string Tag = "seed";                 // progress lines start "[tag] "
        public string Script = "seed.py";           // the generator script, in tools/
        public string SeedJson = "seed.json";       // a finished seed folder holds it
        public Func<string> BundleDir = () => "";   // the mod's data folder's generator/
        public string PythonSetting = "", ScriptSetting = "", ProjectDir = "";
        public bool InProcess;                      // the bundle's Python in the game's process (EmbeddedPython)

        Process proc;
        EmbeddedPython.Job job;
        readonly object gate = new object();
        readonly List<string> lines = new List<string>();
        string status = "", outDir;
        int exitCode = int.MinValue;
        DateTime started;

        public bool Running { get { lock (gate) return (proc != null || job != null) && Exit() == int.MinValue; } }

        int Exit() => job == null ? exitCode : job.Done ? job.ExitCode : int.MinValue;
        public string Status { get { lock (gate) return status; } }
        public double Seconds => (DateTime.Now - started).TotalSeconds;
        public string OutDir => outDir;

        // finished since the last call: (ok, error message, output folder)
        public bool TakeResult(out bool ok, out string error, out string dir)
        {
            lock (gate)
            {
                ok = false; error = null; dir = outDir;
                if (proc == null && job == null) return false;
                var code = Exit();
                if (code == int.MinValue) return false;
                ok = code == 0 && File.Exists(Path.Combine(outDir, SeedJson));
                if (!ok)
                {
                    var prefix = $"[{Tag}] error";
                    var err = lines.LastOrDefault(l => l.StartsWith(prefix));
                    error = err != null ? err.Substring(Tag.Length + 3) : $"the generator stopped (exit {code}): " + (lines.LastOrDefault() ?? "no output");
                }
                proc?.Dispose();
                proc = null;
                job = null;
                exitCode = int.MinValue;
                return true;
            }
        }

        public string Log { get { lock (gate) return string.Join("\n", lines); } }

        // the bundle's python folder when its scripts run in the game's process, else null
        public string EmbeddedDir()
        {
            if (!InProcess || !string.IsNullOrEmpty(PythonSetting)) return null;
            var bundle = BundleDir?.Invoke() ?? "";
            var dir = bundle == "" ? "" : Path.Combine(bundle, "python");
            return EmbeddedPython.Usable(dir) ? dir : null;
        }

        // (python.exe or, in process, python3XX.dll; the script), or an error
        public (string Python, string Script, string Error) Resolve()
        {
            var py = PythonSetting;
            var script = ScriptSetting;
            var bundle = BundleDir?.Invoke() ?? "";
            var embedded = EmbeddedDir();
            if (embedded != null) py = EmbeddedPython.FindDll(embedded);
            if (string.IsNullOrEmpty(py) && bundle != "" && File.Exists(Path.Combine(bundle, "python", "python.exe")))
                py = Path.Combine(bundle, "python", "python.exe");
            if (string.IsNullOrEmpty(script) && bundle != "" && File.Exists(Path.Combine(bundle, "tools", Script)))
                script = Path.Combine(bundle, "tools", Script);
            if (!string.IsNullOrEmpty(ProjectDir))
            {
                if (string.IsNullOrEmpty(py)) py = Path.Combine(ProjectDir, "pr", ".venv", "Scripts", "python.exe");
                if (string.IsNullOrEmpty(script)) script = Path.Combine(ProjectDir, "pr", "tools", Script);
            }
            if (string.IsNullOrEmpty(py) || !File.Exists(py)) return (py, script, "the seed generator isn't installed (no Python found)");
            if (string.IsNullOrEmpty(script) || !File.Exists(script)) return (py, script, $"the seed generator isn't installed (no {Script})");
            return (py, script, null);
        }

        // Starts the script: `--seed SEED --flags=FLAGS --out DIR` and any extra (name, value) pairs
        public string Start(string seed, string flags, string dir, params (string Name, string Value)[] extra)
        {
            lock (gate)
            {
                if (proc != null) return "a seed is already being generated";
                var (py, script, error) = Resolve();
                if (error != null) return error;
                lines.Clear();
                status = "starting";
                outDir = dir;
                exitCode = int.MinValue;
                started = DateTime.Now;
                var embedded = EmbeddedDir();
                if (embedded != null)
                {
                    var args = new List<string> { "--seed", seed, "--flags=" + flags };
                    foreach (var (name, value) in extra) args.Add($"--{name}={value}");
                    args.Add("--out");
                    args.Add(dir);
                    job = EmbeddedPython.Start(embedded, script, args, null, OnLine);
                    Kit.Info($"[{Tag}] generating seed '{seed}' in process ({py}) {script}");
                    return null;
                }
                var psi = new ProcessStartInfo
                {
                    FileName = py,
                    UseShellExecute = false,
                    CreateNoWindow = true,
                    RedirectStandardOutput = true,
                    RedirectStandardError = true,
                    StandardOutputEncoding = Encoding.UTF8,
                    StandardErrorEncoding = Encoding.UTF8,
                    WorkingDirectory = Path.GetDirectoryName(script),
                };
                psi.ArgumentList.Add("-u");
                psi.ArgumentList.Add(script);
                psi.ArgumentList.Add("--seed");
                psi.ArgumentList.Add(seed);
                psi.ArgumentList.Add("--flags=" + flags);  // "=" so a value starting with "-" isn't taken for an option
                foreach (var (name, value) in extra)
                    psi.ArgumentList.Add($"--{name}={value}");
                psi.ArgumentList.Add("--out");
                psi.ArgumentList.Add(dir);
                psi.Environment["PYTHONIOENCODING"] = "utf-8";
                psi.Environment["PYTHONNOUSERSITE"] = "1";
                psi.Environment.Remove("PYTHONHOME");
                psi.Environment.Remove("PYTHONPATH");
                try
                {
                    var p = new Process { StartInfo = psi, EnableRaisingEvents = true };
                    p.OutputDataReceived += (_, e) => OnLine(e.Data);
                    p.ErrorDataReceived += (_, e) => OnLine(e.Data);
                    p.Exited += (_, __) => { lock (gate) { try { exitCode = p.ExitCode; } catch { exitCode = -1; } } };
                    if (!p.Start()) return "couldn't start the generator";
                    p.BeginOutputReadLine();
                    p.BeginErrorReadLine();
                    proc = p;
                    Kit.Info($"[{Tag}] generating seed '{seed}' with {py} {script}");
                    return null;
                }
                catch (Exception e)
                {
                    return "couldn't start the generator: " + e.Message;
                }
            }
        }

        // Runs another of the bundle's scripts and waits (a mod's game-data setup): its exit code, or
        // int.MinValue with `error` set when it didn't start or finish in time
        public int RunScript(string script, IList<string> args, int timeoutMs, Action<string> onLine, out string error)
        {
            error = null;
            var (py, _, err) = Resolve();
            if (py == null || !File.Exists(py)) { error = err ?? "no Python found"; return int.MinValue; }
            var embedded = EmbeddedDir();
            if (embedded != null)
            {
                var j = EmbeddedPython.Start(embedded, script, args, null, onLine);
                if (!j.Wait(timeoutMs))
                {
                    j.Cancel();
                    error = $"it took over {timeoutMs / 60000} minutes";
                    return int.MinValue;
                }
                return j.ExitCode;
            }
            var psi = new ProcessStartInfo
            {
                FileName = py,
                UseShellExecute = false,
                CreateNoWindow = true,
                RedirectStandardOutput = true,
                RedirectStandardError = true,
                StandardOutputEncoding = Encoding.UTF8,
                StandardErrorEncoding = Encoding.UTF8,
                WorkingDirectory = Path.GetDirectoryName(script),
            };
            psi.ArgumentList.Add("-u");
            psi.ArgumentList.Add(script);
            foreach (var a in args) psi.ArgumentList.Add(a);
            psi.Environment["PYTHONIOENCODING"] = "utf-8";
            psi.Environment["PYTHONNOUSERSITE"] = "1";
            psi.Environment.Remove("PYTHONHOME");
            psi.Environment.Remove("PYTHONPATH");
            try
            {
                using var p = new Process { StartInfo = psi };
                p.OutputDataReceived += (_, e) => { if (e.Data != null) onLine(e.Data); };
                p.ErrorDataReceived += (_, e) => { if (e.Data != null) onLine(e.Data); };
                p.Start();
                p.BeginOutputReadLine();
                p.BeginErrorReadLine();
                if (!p.WaitForExit(timeoutMs))
                {
                    try { p.Kill(true); } catch { }
                    error = $"it took over {timeoutMs / 60000} minutes";
                    return int.MinValue;
                }
                p.WaitForExit();    // the output's last lines
                return p.ExitCode;
            }
            catch (Exception e)
            {
                error = "couldn't start it: " + e.Message;
                return int.MinValue;
            }
        }

        void OnLine(string line)
        {
            if (line == null) return;
            var prefix = $"[{Tag}] ";
            lock (gate)
            {
                lines.Add(line);
                if (line.StartsWith(prefix)) status = line.Substring(prefix.Length);
            }
            Kit.Info($"[{Tag} gen] " + line);
        }

        public void Cancel()
        {
            lock (gate)
            {
                try { if (proc != null && !proc.HasExited) proc.Kill(true); } catch { }
                job?.Cancel();
            }
        }
    }
}
