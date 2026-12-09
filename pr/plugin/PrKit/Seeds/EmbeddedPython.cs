using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.Json;
using System.Threading;

namespace PrKit.Seeds
{
    // A mod's Python scripts (seed generator, game-data setup) run inside the game process: the
    // bundle's python3XX.dll is loaded here and its scripts run on one worker thread, so the player
    // zip carries no python.exe (2026-11-29: Nexus quarantined every mod file that had one).
    //  - One interpreter per game session (CPython can't be restarted reliably); a job's scripts get
    //    fresh modules: everything outside the Python folder is dropped from sys.modules before and
    //    after a run, as a new process would start (a mod's seeds match the website's that way).
    //  - Each job also gets back sys.argv/path/meta_path/path_hooks, the working folder, os.environ,
    //    the recursion limit and the logging root's handlers (a mod's log/ calls logging.basicConfig).
    //  - sys._prkit_embedded = True; sys._prkit_sandbox(script, args, env, cwd) -> exit code runs a
    //    script the same way from Python: tools/pyproc.py uses it where a script started another
    //    Python (a mod's seed tool starting its runner).
    //  - Home = the bundle's python folder; the player's own Python (PYTHONPATH, PYTHONHOME, user
    //    site-packages) is ignored (Py_IsolatedFlag etc.). Only 3.12-era embedding calls are used
    //    (Py_SetPythonHome was removed in 3.13): the bundle copies 3.12.
    public static class EmbeddedPython
    {
        public sealed class Job
        {
            internal string Script;
            internal List<string> Args;
            internal Dictionary<string, string> Env;
            internal string Cwd;
            internal Action<string> OnLine;
            internal readonly ManualResetEventSlim Finished = new ManualResetEventSlim(false);
            internal volatile bool Started, Cancelled;
            public int ExitCode { get; internal set; } = int.MinValue;
            public bool Done => Finished.IsSet;
            public bool Wait(int ms) => Finished.Wait(ms);
            public void Cancel() => EmbeddedPython.Cancel(this);
        }

        // the interpreter DLL in a bundle's python folder (python312.dll; not the python3.dll forwarder)
        public static string FindDll(string pythonDir)
        {
            if (string.IsNullOrEmpty(pythonDir) || !Directory.Exists(pythonDir)) return null;
            return Directory.GetFiles(pythonDir, "python3*.dll")
                .Where(f => Path.GetFileNameWithoutExtension(f).Length > "python3".Length)
                .OrderByDescending(f => f, StringComparer.OrdinalIgnoreCase).FirstOrDefault();
        }

        public static bool Usable(string pythonDir) => FindDll(pythonDir) != null;

        // queues `python script args...` (cwd: the script's folder when null); onLine gets each line of
        // its stdout and stderr, on the worker thread
        public static Job Start(string pythonDir, string script, IEnumerable<string> args,
                                IDictionary<string, string> env, Action<string> onLine, string cwd = null)
        {
            var job = new Job
            {
                Script = Path.GetFullPath(script), Args = args?.ToList() ?? new List<string>(),
                Env = env != null ? new Dictionary<string, string>(env) : new Dictionary<string, string>(),
                Cwd = cwd, OnLine = onLine ?? (_ => { }),
            };
            lock (gate)
            {
                if (home == null) home = Path.GetFullPath(pythonDir);
                else if (!string.Equals(home, Path.GetFullPath(pythonDir), StringComparison.OrdinalIgnoreCase))
                {
                    job.OnLine($"error: Python already runs from {home}, not {pythonDir}");
                    job.ExitCode = 1;
                    job.Finished.Set();
                    return job;
                }
                if (worker == null)
                {
                    worker = new Thread(Work) { IsBackground = true, Name = "PrKit Python" };
                    worker.Start();
                }
            }
            queue.Add(job);
            return job;
        }

        // ---------------------------------------------------------------- worker

        static readonly object gate = new object();
        static readonly BlockingCollection<Job> queue = new BlockingCollection<Job>();
        static Thread worker;
        static string home, initError;
        static volatile Job current;
        static uint threadIdent;
        static LineCallback lineCallback;   // kept alive: Python holds its address
        static IntPtr dll;

        [UnmanagedFunctionPointer(CallingConvention.Cdecl)] delegate void LineCallback(IntPtr utf8);
        [UnmanagedFunctionPointer(CallingConvention.Cdecl)] delegate void VoidInt(int x);
        [UnmanagedFunctionPointer(CallingConvention.Cdecl)] delegate void VoidPtr(IntPtr x);
        [UnmanagedFunctionPointer(CallingConvention.Cdecl)] delegate int IntBytes(byte[] utf8z);
        [UnmanagedFunctionPointer(CallingConvention.Cdecl)] delegate IntPtr PtrVoid();
        [UnmanagedFunctionPointer(CallingConvention.Cdecl)] delegate int IntVoid();
        [UnmanagedFunctionPointer(CallingConvention.Cdecl)] delegate uint UIntVoid();
        [UnmanagedFunctionPointer(CallingConvention.Cdecl)] delegate int SetAsyncExc(uint id, IntPtr exc);

        static IntBytes runString;
        static PtrVoid saveThread;
        static VoidPtr restoreThread;
        static IntVoid gilEnsure;
        static VoidInt gilRelease;
        static SetAsyncExc setAsyncExc;
        static IntPtr keyboardInterrupt;
        static IntPtr threadState;      // the worker's, while it waits between jobs

        static T Fn<T>(string name) where T : Delegate =>
            Marshal.GetDelegateForFunctionPointer<T>(NativeLibrary.GetExport(dll, name));

        static void SetFlag(string name, int value) => Marshal.WriteInt32(NativeLibrary.GetExport(dll, name), value);

        static string Init()
        {
            var path = FindDll(home);
            if (path == null) return $"no python3XX.dll in {home}";
            // a failed Py_InitializeEx ends the process (Py_FatalError): check its standard library first
            if (!File.Exists(Path.Combine(home, "Lib", "encodings", "__init__.py"))
                && !Directory.GetFiles(home, "python3*.zip").Any())
                return $"{home} has no standard library (Lib/encodings)";
            // its own runtime first: Windows looks for a DLL's dependencies beside the game's .exe, not beside it
            foreach (var dep in new[] { "vcruntime140.dll", "vcruntime140_1.dll" })
            {
                var p = Path.Combine(home, dep);
                if (File.Exists(p)) NativeLibrary.TryLoad(p, out _);
            }
            dll = NativeLibrary.Load(path);
            // the bundle's Python only: no environment variables, user site-packages or site module
            SetFlag("Py_IsolatedFlag", 1);
            SetFlag("Py_IgnoreEnvironmentFlag", 1);
            SetFlag("Py_NoUserSiteDirectory", 1);
            SetFlag("Py_NoSiteFlag", 1);
            SetFlag("Py_DontWriteBytecodeFlag", 1);   // the bundle ships its .pyc; nothing to write next to it
            Fn<VoidPtr>("Py_SetPythonHome")(Marshal.StringToHGlobalUni(home));   // kept for the process's life
            Fn<VoidInt>("Py_InitializeEx")(0);  // 0: no signal handlers in the game's process
            runString = Fn<IntBytes>("PyRun_SimpleString");
            saveThread = Fn<PtrVoid>("PyEval_SaveThread");
            restoreThread = Fn<VoidPtr>("PyEval_RestoreThread");
            gilEnsure = Fn<IntVoid>("PyGILState_Ensure");
            gilRelease = Fn<VoidInt>("PyGILState_Release");
            setAsyncExc = Fn<SetAsyncExc>("PyThreadState_SetAsyncExc");
            keyboardInterrupt = Marshal.ReadIntPtr(NativeLibrary.GetExport(dll, "PyExc_KeyboardInterrupt"));
            threadIdent = Fn<UIntVoid>("PyThread_get_thread_ident")();
            lineCallback = OnNativeLine;
            var addr = Marshal.GetFunctionPointerForDelegate(lineCallback).ToInt64();
            var boot = Boot.Replace("CALLBACK_ADDRESS", addr.ToString());
            if (runString(Z(boot)) != 0) return "the Python host didn't start (its traceback is in the log above)";
            return null;
        }

        static byte[] Z(string s)
        {
            var b = Encoding.UTF8.GetBytes(s);
            Array.Resize(ref b, b.Length + 1);
            return b;
        }

        static void OnNativeLine(IntPtr utf8)
        {
            var line = Marshal.PtrToStringUTF8(utf8) ?? "";
            var job = current;
            if (line.StartsWith("\u0001exit:", StringComparison.Ordinal))
            {
                if (job != null && int.TryParse(line.Substring(6), out var code)) job.ExitCode = code;
                return;
            }
            if (job != null)
            {
                try { job.OnLine(line); } catch (Exception e) { Kit.Warn("[python] line handler: " + e.Message); }
            }
            else Kit.Info("[python] " + line);
        }

        static void Work()
        {
            try { initError = Init(); }
            catch (Exception e) { initError = "Python couldn't start: " + e.Message; }
            if (initError != null) Kit.Error("[python] " + initError);
            else threadState = saveThread();     // the GIL is free between jobs (Cancel takes it)
            foreach (var job in queue.GetConsumingEnumerable())
            {
                current = job;
                try
                {
                    if (initError != null || job.Cancelled)
                    {
                        job.OnLine("error: " + (initError ?? "cancelled"));
                        job.ExitCode = 1;
                        continue;
                    }
                    var spec = JsonSerializer.Serialize(new Dictionary<string, object>
                    {
                        ["script"] = job.Script, ["args"] = job.Args, ["env"] = job.Env, ["cwd"] = job.Cwd,
                    });
                    var b64 = Convert.ToBase64String(Encoding.UTF8.GetBytes(spec));
                    restoreThread(threadState);
                    job.Started = true;
                    try { runString(Z($"_prkit_job('{b64}')\n")); }
                    finally
                    {
                        job.Started = false;
                        threadState = saveThread();
                    }
                    if (job.ExitCode == int.MinValue) job.ExitCode = 1;
                }
                catch (Exception e)
                {
                    try { job.OnLine("error: " + e.Message); } catch { }
                    job.ExitCode = 1;
                }
                finally
                {
                    current = null;
                    job.Finished.Set();
                }
            }
        }

        // a KeyboardInterrupt in the running script; a queued job just doesn't start
        static void Cancel(Job job)
        {
            if (job.Done) return;
            if (current != job || !job.Started || setAsyncExc == null)
            {
                job.Cancelled = true;
                return;
            }
            var g = gilEnsure();
            try { if (current == job && job.Started) setAsyncExc(threadIdent, keyboardInterrupt); }
            finally { gilRelease(g); }
        }

        // the Python side: output to the game's log through LineCallback, the sandboxed runner
        const string Boot = @"
import sys, os, io, ctypes, runpy, traceback, base64, json, logging
sys._prkit_embedded = True
sys.dont_write_bytecode = True
_prkit_cb = ctypes.CFUNCTYPE(None, ctypes.c_char_p)(CALLBACK_ADDRESS)

class _PrkitOut(io.TextIOBase):
    encoding = 'utf-8'
    errors = 'replace'
    def __init__(self):
        self._buf = ''
    def writable(self):
        return True
    def isatty(self):
        return False
    def write(self, text):
        if not isinstance(text, str):
            text = str(text)
        self._buf += text
        if '\n' in self._buf:
            *lines, self._buf = self._buf.split('\n')
            for line in lines:
                _prkit_cb(line.rstrip('\r').encode('utf-8', 'replace'))
        return len(text)
    def flush(self):
        pass
    def finish(self):
        if self._buf:
            _prkit_cb(self._buf.encode('utf-8', 'replace'))
            self._buf = ''

sys.stdout = sys.__stdout__ = _PrkitOut()
sys.stderr = sys.__stderr__ = sys.stdout
_prkit_home = os.path.normcase(os.path.abspath(sys.base_prefix)) + os.sep
_prkit_path = list(sys.path)

def _prkit_out(p):
    return not os.path.normcase(os.path.abspath(p)).startswith(_prkit_home)

def _prkit_ours(name, m):
    # a module the run made (a randomizer, the porter): anything not from the Python folder or built in
    if name == '__main__' or name in sys.builtin_module_names or m is None:
        return False
    if not isinstance(m, type(sys)):
        return True     # an object a script put there (a randomizer's objectives/__init__.py: sys.modules[__name__] = Objectives())
    try:
        f = getattr(m, '__file__', None)
        if f:
            return _prkit_out(f)
        p = getattr(m, '__path__', None)
        # a namespace package's _NamespacePath recomputes from its parent when iterated: read its list
        paths = list(getattr(p, '_path', None) or []) if p is not None and not isinstance(p, list) else list(p or [])
        return any(_prkit_out(x) for x in paths)
    except Exception:
        return True

def _prkit_drop():
    ours = [k for k, m in list(sys.modules.items()) if _prkit_ours(k, m)]
    for k in ours:
        sys.modules.pop(k, None)
    return ours

def _prkit_sandbox(script, args, env=None, cwd=None):
    script = os.path.abspath(script)
    modules = dict(sys.modules)
    saved = {k: modules[k] for k in _prkit_drop()}
    argv, path, meta, hooks = sys.argv, list(sys.path), list(sys.meta_path), list(sys.path_hooks)
    here, environ, limit = os.getcwd(), dict(os.environ), sys.getrecursionlimit()
    root = logging.getLogger()
    handlers, level = list(root.handlers), root.level
    sys.path_importer_cache.clear()
    code = 0
    try:
        sys.argv = [script] + list(args)
        sys.path[:] = [os.path.dirname(script)] + _prkit_path
        os.environ.update(env or {})
        os.chdir(cwd or os.path.dirname(script))
        runpy.run_path(script, run_name='__main__')
    except SystemExit as e:
        c = e.code
        if c is None:
            code = 0
        elif isinstance(c, int):
            code = c
        else:
            print(c, file=sys.stderr)
            code = 1
    except BaseException:
        traceback.print_exc()
        code = 1
    finally:
        os.chdir(here)
        os.environ.clear()
        os.environ.update(environ)
        sys.argv, sys.meta_path[:], sys.path_hooks[:] = argv, meta, hooks
        sys.path[:] = path
        sys.setrecursionlimit(limit)
        for h in root.handlers[:]:
            if h not in handlers:
                root.removeHandler(h)
                try:
                    h.close()
                except Exception:
                    pass
        root.setLevel(level)
        _prkit_drop()
        sys.modules.update(saved)
        sys.path_importer_cache.clear()
    return code

sys._prkit_sandbox = _prkit_sandbox

def _prkit_job(spec):
    j = json.loads(base64.b64decode(spec).decode('utf-8'))
    code = 1
    try:
        code = _prkit_sandbox(j['script'], j['args'], j['env'], j['cwd'])
    except BaseException:
        traceback.print_exc()
    finally:
        sys.stdout.finish()
        import gc
        gc.collect()
        _prkit_cb(('\x01exit:%d' % code).encode())
";
    }
}
