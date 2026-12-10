using System;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Text.Json;

namespace PrKit.Seeds
{
    // A mod's copies of the game's own files (its generator's vanilla folder and cache, the baseline, the
    // Magicite folder) are made on the player's machine from their own game: a distributed mod carries none
    // of them (tools/gamedata.py, the mod's <mod>_gamedata.py; MODDING.md "Game files made on the player's
    // machine"). generator/gamedata.json lists them; the setup writes generator/vanilla/.complete (that
    // manifest's id) last. Call EnsureSetUp from the plugin's Load before anything reads them: a mod plugin
    // that loads before Magicite (BepInEx orders independent plugins by GUID) gets its Magicite folder made on
    // the same start, no restart. Taken from a mod's own game-data code (2026-11-12), in the kit since 2026-11-20.
    // A mod may keep its own copy.
    public sealed class GameData
    {
        public string Tag = "[mod]";               // log prefix
        public string Title = "the mod";           // in the log: "making <Title>'s copies of the game's files"
        public string Script = "gamedata.py";      // <mod>_gamedata.py, in generator/tools
        public string MagiciteFolder = "";         // the mod's Magicite folder name
        public ModDataDir Data;                    // the mod's data folder (its generator/)
        public SeedGenerator Generator;            // whose Python runs the setup (bundled, config, project)
        public Action<string> Info = _ => { }, Fail = _ => { };
        public int TimeoutMs = 15 * 60 * 1000;
        public string Error;                       // the last setup's failure, for the mod's screen

        public bool Done
        {
            get
            {
                var gen = Data.Generator;
                var manifest = Path.Combine(gen, "gamedata.json");
                if (!File.Exists(manifest)) return true;       // a build without a manifest carries the files
                try
                {
                    using var doc = JsonDocument.Parse(File.ReadAllText(manifest));
                    var id = doc.RootElement.GetProperty("id").GetString() ?? "";
                    var mark = Path.Combine(gen, "vanilla", ".complete");
                    return File.Exists(mark) && File.ReadAllText(mark).Trim() == id;
                }
                catch { return false; }
            }
        }

        public void EnsureSetUp()
        {
            var gen = Data.Generator;
            var manifest = Path.Combine(gen, "gamedata.json");
            if (!File.Exists(manifest)) return;
            try
            {
                using var _ = JsonDocument.Parse(File.ReadAllText(manifest));
            }
            catch (Exception e)
            {
                Error = $"{manifest}: {e.Message}";
                Fail($"{Tag} game data: {Error}");
                return;
            }
            if (Done) return;
            var script = Path.Combine(gen, "tools", Script);
            if (!File.Exists(script))
            {
                Error = $"no {script}";
                Fail($"{Tag} game data can't be made: {Error}");
                return;
            }
            Info($"{Tag} game data: making {Title}'s copies of the game's files from this game (once, about ten seconds)");
            var output = new StringBuilder();
            var sw = Stopwatch.StartNew();
            // in the game's process when the bundle's Python allows (SeedGenerator.InProcess), else python.exe
            var code = Generator.RunScript(script, new[] { "setup", "--game", BepInEx.Paths.GameRootPath, "--magicite", MagiciteDir.FolderPath(MagiciteFolder) },
                                       TimeoutMs, line => { lock (output) output.AppendLine(line); }, out var runError);
            if (runError != null) Error = "the setup didn't run: " + runError;
            else if (code != 0) Error = $"the setup failed (exit {code})";
            string text;
            lock (output) text = output.ToString().TrimEnd();
            if (Error == null && Done)
            {
                Info($"{Tag} game data made in {sw.Elapsed.TotalSeconds:0} s: {Last(text)}");
                return;
            }
            Error ??= "the setup didn't finish";
            Fail($"{Tag} game data: {Error}; seeds stay off until it works (it runs again next start):\n{Tail(text, 1500)}");
        }

        static string Last(string text)
        {
            var i = text.LastIndexOf('\n');
            return i < 0 ? text : text.Substring(i + 1);
        }

        static string Tail(string text, int n) => text.Length <= n ? text : text.Substring(text.Length - n);
    }
}
