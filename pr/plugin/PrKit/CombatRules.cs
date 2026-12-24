#if PRKIT_PORTS   // the SNES port hosts' parts (FF IV-VI builds: PrKit.props)
using System;
using System.IO;
using System.Linq;
using System.Text.Json;
using BepInEx.Configuration;

namespace PrKit
{
    // Which battle rules an installed SNES port plays by: the SNES's (its monster AI scripts and its own battle-engine
    // routines: SnesAiPort, SnesEnginePort) or the PR's own. The hooks ask on every call, so a choice made after
    // start-up (a seed flag picked in the title menu) holds from the next turn. Decided in this order:
    //   1. Set(): a mod's own switch (a seed flag), until Set(null)
    //   2. the player's config: [Kit] CombatRules = Port | SNES | PR (Port: go on to 3)
    //   3. combat.json in the port's Magicite folder ({"rules": "snes" | "pr"}), written at port time
    //   4. SNES: a port that ships SNES AI or engine packages and says nothing else plays by them
    // Every kit plugin compiles this class, so steps 1 and 2 live in the AppDomain: any plugin's Set or config reaches
    // the plugin that hosts the port. Harness: `combat [status|snes|pr|port]`.
    public static class CombatRules
    {
        public const string PackageFile = "combat.json";
        const string ForcedKey = "prkit.combat.forced";      // "snes" / "pr" / null
        const string ForcedByKey = "prkit.combat.forced_by";
        const string ConfigKey = "prkit.combat.config";      // the first plugin config that says SNES or PR

        static bool registered, portRead;
        static bool? portRule;
        static string portFolder;
        static JsonElement portDocument;

        // Another of the port's battle choices in its combat.json (a string value, lower case), or null: what the port
        // says for a kit feature that has a switch of its own (FF V's SNES ATB: "atb").
        public static string PortValue(string key)
        {
            return PortSetting(key) is { ValueKind: JsonValueKind.String } v ? v.GetString().Trim().ToLowerInvariant() : null;
        }

        // ... and any of them as written (a number, an object with a rule's own numbers), or null
        public static JsonElement? PortSetting(string key)
        {
            ReadPort();
            return portDocument.ValueKind == JsonValueKind.Object && portDocument.TryGetProperty(key, out var v) ? v : null;
        }

        // the folder of the port whose combat.json was read, or null
        public static string PortFolder { get { ReadPort(); return portFolder; } }

        public static bool Snes => Decide(out _);
        public static bool Pr => !Snes;

        // A mod's own switch: true = SNES rules, false = the PR's, null = back to the config and the port's default.
        public static void Set(bool? snes, string by = null)
        {
            var d = AppDomain.CurrentDomain;
            lock (d)
            {
                d.SetData(ForcedKey, snes == null ? null : snes.Value ? "snes" : "pr");
                d.SetData(ForcedByKey, snes == null ? null : by ?? Kit.ModName);
            }
            Kit.Info("[combat] " + Status());
        }

        // FeatureHost binds it for every plugin; the first one whose config picks a side decides for the process.
        public static void Bind(ConfigFile config)
        {
            var value = config.Bind("Kit", "CombatRules", "Port",
                new ConfigDescription("Battle rules for an installed SNES port: Port (what the port says), SNES (its monster " +
                                      "AI and battle routines), PR (the Pixel Remaster's own).",
                                      new AcceptableValueList<string>("Port", "SNES", "PR"))).Value;
            string v = Normal(value);
            if (v != null)
            {
                var d = AppDomain.CurrentDomain;
                lock (d) { if (d.GetData(ConfigKey) == null) d.SetData(ConfigKey, v); }
            }
            if (registered) return;
            registered = true;
            Harness.Register("combat", Command, "combat [status|snes|pr|port]: the installed port's battle rules (CombatRules)");
        }

        public static string Status()
        {
            bool snes = Decide(out string why);
            return $"{(snes ? "SNES" : "PR")} rules ({why})";
        }

        static bool Decide(out string why)
        {
            var d = AppDomain.CurrentDomain;
            if (d.GetData(ForcedKey) is string f) { why = "set by " + (d.GetData(ForcedByKey) as string ?? "a mod"); return f == "snes"; }
            if (d.GetData(ConfigKey) is string c) { why = "the config"; return c == "snes"; }
            ReadPort();
            if (portRule != null) { why = $"{Path.GetFileName(portFolder)}'s {PackageFile}"; return portRule.Value; }
            why = "no choice made: the port's SNES packages";
            return true;
        }

        static string Normal(string v)
        {
            switch ((v ?? "").Trim().ToLowerInvariant())
            {
                case "snes": return "snes";
                case "pr": return "pr";
                default: return null;
            }
        }

        // the port's combat.json read again at the next question (a new port installed while the game runs)
        public static void Reread()
        {
            portRead = false;
            portRule = null;
            portFolder = null;
            portDocument = default;
        }

        // the one port folder with a combat.json (several: none counts, like the AI and engine hosts)
        static void ReadPort()
        {
            if (portRead) return;
            portRead = true;
            try
            {
                var dir = MagiciteDir.ImportDir;
                if (!Directory.Exists(dir)) return;
                var found = Directory.GetDirectories(dir).Where(x => File.Exists(Path.Combine(x, PackageFile))).OrderBy(x => x).ToArray();
                if (found.Length != 1)
                {
                    if (found.Length > 1) Kit.Warn("[combat] several ports' " + PackageFile + ", none read: " + string.Join(", ", found.Select(Path.GetFileName)));
                    return;
                }
                using var doc = JsonDocument.Parse(File.ReadAllBytes(Path.Combine(found[0], PackageFile)));
                portDocument = doc.RootElement.Clone();
                string rules = doc.RootElement.TryGetProperty("rules", out var r) ? Normal(r.GetString()) : null;
                if (rules == null) { Kit.Warn($"[combat] {found[0]}: no \"rules\": snes or pr"); return; }
                portFolder = found[0];
                portRule = rules == "snes";
            }
            catch (Exception e) { Kit.Warn("[combat] " + PackageFile + ": " + e.Message); }
        }

        static string Command(string[] a)
        {
            string sub = a.Length > 0 ? a[0].ToLowerInvariant() : "status";
            switch (sub)
            {
                case "status": return "combat: " + Status();
                case "snes": Set(true, "harness"); return "combat: " + Status();
                case "pr": Set(false, "harness"); return "combat: " + Status();
                case "port": Set(null); return "combat: " + Status();
                default: return "usage: combat [status|snes|pr|port]";
            }
        }
    }
}
#endif
