using System;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Threading.Tasks;

namespace PrKit.Events
{
    // The event VM for players: a port built for the VM (tools/port.py: event_vm.json and its dialect,
    // event_dialect.json, in the port's Magicite folder) plays its events with no plugin of its own. Any kit plugin
    // hosts it: FeatureHost calls Start at load and Update every frame (a plugin without a FeatureHost makes the two
    // calls itself).
    //  - Which mod: the Magicite folder (MagiciteDir.ImportDir/<Mod>) that holds event_vm.json. One active mod is
    //    installed at a time; with two such folders neither runs (their data would be mixed anyway).
    //  - Which dialect: the package names it ("dialect", a file beside it; default event_dialect.json), and its game
    //    must be the running one. Nothing here knows a game.
    //  - Once per process: each plugin compiles its own copy of the kit, so one copy claims the VM in AppDomain data
    //    (PortClaim: the plugin that ships the port first, any other copy only when none does); the others stand aside
    //    and send their harness's `snesev` commands to it.
    //  - The package (megabytes of JSON) is read off the main thread; the router and the kit's script commands go on
    //    once it is in. A save loaded before that keeps its event state for then (SnesEventRunner.Persist).
    // Harness: `snesev host` says what the host found and did.
    public static class SnesEventHost
    {
        public const string PackageFile = "event_vm.json", DialectFile = "event_dialect.json";
        const string ClaimKey = "prkit.events.host";          // Func<string[], string>: the hosting copy's snesev
        const string ByKey = "prkit.events.host.by";          // the hosting plugin's name

        public static string State { get; private set; } = "not started";
        public static bool Hosting { get; private set; }
        public static string Folder { get; private set; }

        static bool started;
        static HarmonyLib.Harmony harmony;
        static Task<(SnesEventDialect Dialect, SnesEventPackage Package, string DialectPath)> loading;
        static System.Diagnostics.Stopwatch clock;

        // another kit copy's snesev, when that copy hosts the VM (null: this copy answers its own)
        public static Func<string[], string> Other =>
            !Hosting && AppDomain.CurrentDomain.GetData(ClaimKey) is Func<string[], string> f ? f : null;

        public static string HostedBy => AppDomain.CurrentDomain.GetData(ByKey) as string;

        public static void Start(HarmonyLib.Harmony h)
        {
            if (started) return;
            started = true;
            harmony = h;
            try
            {
                var found = Find();
                if (found.Length == 0) { State = "no port package in " + MagiciteDir.ImportDir; return; }
                if (found.Length > 1)
                {
                    State = "several ports' packages, none run: " + string.Join(", ", found.Select(Path.GetFileName));
                    Kit.Warn("[snesev] " + State);
                    return;
                }
                var turn = PortClaim.Check(found[0], () => Start(h), out string why);
                if (turn != PortClaim.Turn.Claim)
                {
                    State = why;
                    if (turn == PortClaim.Turn.Wait) started = false;   // the retry starts it again on the first frame
                    return;
                }
                var d = AppDomain.CurrentDomain;
                lock (d)
                {
                    if (d.GetData(ClaimKey) != null)
                    {
                        State = PortClaim.Taken("snesev", HostedBy, found[0]);
                        return;
                    }
                    d.SetData(ClaimKey, (Func<string[], string>)SnesEventRunner.Command);
                    d.SetData(ByKey, Kit.ModName);
                    Hosting = true;
                }
                Folder = found[0];
                SnesEventRunner.Persist(h);
                string folder = Folder;
                clock = System.Diagnostics.Stopwatch.StartNew();
                loading = Task.Run(() => Read(folder));
                State = $"loading {Path.GetFileName(folder)}";
                Kit.Info($"[snesev] host: {Path.Combine(folder, PackageFile)}, read in the background");
            }
            catch (Exception e)
            {
                State = $"error: {e.GetType().Name}: {e.Message}";
                Kit.Warn("[snesev] host: " + State);
            }
        }

        // The port's package read again (its Magicite folder changed while the game runs: a new seed): this copy, if it
        // hosts, reads it in the background as at startup and installs it in place of the old one (a fresh VM state);
        // a copy that found no package at startup looks again and claims the VM as Start does. Between games only.
        public static string Reload()
        {
            if (!started) return "not started";
            if (loading != null) return "still loading";
            if (!Hosting)
            {
                if (Other != null) return $"hosted by {HostedBy ?? "another plugin"}";
                started = false;
                Start(harmony);
                return Hosting ? null : State;
            }
            var found = Find();
            if (found.Length != 1) return State = found.Length == 0 ? "no port package in " + MagiciteDir.ImportDir
                                                     : "several ports' packages: " + string.Join(", ", found.Select(Path.GetFileName));
            Folder = found[0];
            string folder = Folder;
            clock = System.Diagnostics.Stopwatch.StartNew();
            loading = Task.Run(() => Read(folder));
            State = $"reloading {Path.GetFileName(folder)}";
            Kit.Info($"[snesev] host: {Path.Combine(folder, PackageFile)} read again in the background");
            return null;
        }

        // the package is in (after Start or Reload)
        public static bool Loaded => Hosting && loading == null && SnesEventRunner.Package != null;

        // the Magicite folders that hold a port's package
        static string[] Find()
        {
            var dir = MagiciteDir.ImportDir;
            if (!Directory.Exists(dir)) return Array.Empty<string>();
            return Directory.GetDirectories(dir).Where(f => File.Exists(Path.Combine(f, PackageFile))).OrderBy(f => f).ToArray();
        }

        // off the main thread: JSON only, nothing of the game's
        static (SnesEventDialect, SnesEventPackage, string) Read(string folder)
        {
            var package = SnesEventPackage.Load(Path.Combine(folder, PackageFile));
            var dialectPath = Path.Combine(folder, string.IsNullOrEmpty(package.Dialect) ? DialectFile : package.Dialect);
            SnesEventDialect dialect;
            using (var doc = JsonDocument.Parse(File.ReadAllBytes(dialectPath))) dialect = SnesEventDialect.Parse(doc.RootElement);
            return (dialect, package, dialectPath);
        }

        // every frame, from the hosting plugin
        public static void Update()
        {
            PortClaim.Update();
            if (!Hosting) return;
            if (loading != null && loading.IsCompleted)
            {
                var t = loading;
                loading = null;
                Finish(t);
            }
            SnesEventRunner.Update();
            PortStart.Update();
            RoomBackdrops.Update();
        }

        static void Finish(Task<(SnesEventDialect Dialect, SnesEventPackage Package, string DialectPath)> t)
        {
            if (t.IsFaulted)
            {
                var e = t.Exception?.GetBaseException();
                State = $"error: {Path.GetFileName(Folder)}: {e?.GetType().Name}: {e?.Message}";
                Kit.Warn("[snesev] host: " + State);
                return;
            }
            var (dialect, package, dialectPath) = t.Result;
            string game = Game.Current.ToString();
            if (!string.Equals(dialect.Game, game, StringComparison.OrdinalIgnoreCase) ||
                package.Game.Length > 0 && !string.Equals(package.Game, dialect.Game, StringComparison.OrdinalIgnoreCase))
            {
                State = $"{Path.GetFileName(Folder)}: a package for {package.Game} with a {dialect.Game} dialect, the game is {game}: off";
                Kit.Warn("[snesev] host: " + State);
                return;
            }
            SnesEventRunner.Install(dialect, package);
            SnesEventRouter.Enable(harmony);
            if (package.Start != null) PortStart.Enable(harmony);   // the port's own New Game start
            State = $"hosting {Path.GetFileName(Folder)} in {Kit.ModName}: {package.Name}, {package.Code.Length} code bytes, " +
                    $"{package.Dialog.Count} lines, {package.Owned.Count} owned SNES maps; {Path.GetFileName(dialectPath)}; " +
                    $"routing on ({clock.ElapsedMilliseconds} ms)";
            Kit.Info("[snesev] host: " + State);
        }
    }
}
