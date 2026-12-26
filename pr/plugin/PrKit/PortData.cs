#if PRKIT_PORTS   // the SNES port hosts' parts (FF IV-VI builds: PrKit.props)
using System;
using System.IO;
using System.Linq;

namespace PrKit
{
    // Whether an installed mod's data turns the kit's port hosts on: a Magicite folder holding a port package (the
    // SNES event VM's, the monster AI's, the battle engine's, or a port's battle rules). Without one, FeatureHost starts
    // none of them: no Harmony patches, no config entries, no per-frame work, so a plugin that ships no port behaves as
    // it did before the hosts were in the kit. Read where the hosts start, and again by FeatureHost.ReloadPort (a port
    // installed while the game runs, between games).
    public static class PortData
    {
        public static readonly string[] Packages =
            { Events.SnesEventHost.PackageFile, Ai.SnesAiPort.PackageFile, Engine.SnesEnginePort.PackageFile, CombatRules.PackageFile };

        // the Magicite folders that hold this file, by name
        public static string[] FoldersWith(string file)
        {
            var dir = MagiciteDir.ImportDir;
            return Directory.Exists(dir) ? Directory.GetDirectories(dir).Where(f => File.Exists(Path.Combine(f, file))).OrderBy(f => f).ToArray() : Array.Empty<string>();
        }

        static bool? present;
        public static string Found { get; private set; }

        public static bool Present => present ??= Scan();

        public static void Rescan() { present = null; Found = null; }

        static bool Scan()
        {
            try
            {
                var dir = MagiciteDir.ImportDir;
                if (!Directory.Exists(dir)) return false;
                foreach (var f in Directory.GetDirectories(dir).OrderBy(x => x))
                {
                    var p = Packages.FirstOrDefault(n => File.Exists(Path.Combine(f, n)));
                    if (p == null) continue;
                    Found = $"{Path.GetFileName(f)}/{p}";
                    return true;
                }
            }
            catch (Exception e) { Kit.Warn($"[kit] port data: {e.Message}"); }
            return false;
        }
    }
}
#endif
