using System;
using System.Collections.Generic;
using Last.Management;

namespace PrKit
{
    // Config values a mod gives a new game: the PR's Config menu opens only once a game runs, so a mod whose
    // games start from its own screen (a seed) can set the values its players want from the first battle.
    // First used for Worlds Collide (a player, 2026-12-09: "have starting a new seed set them to reasonable
    // values (BS Fast, BTS Very Fast, DMS Run, CM On)"). Each value the mod leaves null stays as the game has it.
    // Speeds are the Config menu's indexes, 0 = Very Slow .. 4 = Very Fast (MSG_CFG_INF_48..52); auto-dash is
    // the field's "run without holding the button" (Config.IsAutoDash, nonzero = on: FieldMap's toggle,
    // decompiled tools/decomp/wc_autodash).
    public static class NewGameConfig
    {
        public static readonly string[] SpeedNames = { "Very Slow", "Slow", "Normal", "Fast", "Very Fast" };

        // a speed's index from its name ("Very Fast", "veryfast", "4"); -1: "Keep" or unknown (leave the game's)
        public static int Speed(string name)
        {
            string n = (name ?? "").Replace(" ", "").Trim();
            if (int.TryParse(n, out int i)) return i >= 0 && i < SpeedNames.Length ? i : -1;
            for (int k = 0; k < SpeedNames.Length; k++)
                if (string.Equals(SpeedNames[k].Replace(" ", ""), n, StringComparison.OrdinalIgnoreCase)) return k;
            return -1;
        }

        public static string Apply(int battleSpeed, int battleMessageSpeed, bool? autoDash, bool? cursorMemory)
        {
            var cfg = UserDataManager.Instance()?.Config;
            var client = ConfigClient.Instance();
            if (cfg == null || client == null) return "no config yet";
            var notes = new List<string>();
            if (battleSpeed >= 0) { notes.Add($"battle speed {cfg.BattleSpeed} -> {battleSpeed}"); client.SetBattleSpeed(battleSpeed); }
            if (battleMessageSpeed >= 0) { notes.Add($"battle messages {cfg.BattleMessageSpeed} -> {battleMessageSpeed}"); client.SetBattleMessageSpeed(battleMessageSpeed); }
            if (autoDash.HasValue) { notes.Add($"auto-dash {cfg.IsAutoDash} -> {(autoDash.Value ? 1 : 0)}"); client.SetIsAutoDash(autoDash.Value ? 1 : 0); }
            if (cursorMemory.HasValue) { notes.Add($"cursor memory {cfg.IsCursorMemory} -> {cursorMemory.Value}"); client.SetIsCursorMemory(cursorMemory.Value); }
            return notes.Count > 0 ? string.Join(", ", notes) : "nothing to set";
        }
    }
}
