using System;
using System.Collections.Generic;
using System.Linq;

namespace PrKit.Ff6
{
    public enum CommandWeaponListResult { Unavailable, Unchanged, Replaced, Unexpected }

    // The weapons that allow Runic and Bushido from a randomizer's seed (tools/seed_info.py command_weapons: PR
    // weapon content ids per command, from the SNES's weapon bits). The PR keeps both lists in code
    // (Serial.FF6.Management.BlockMagicSwordData / KillingSwordData .ValidWeaponContentId, vanilla's SNES bits):
    // set to the seed's while one is active, the game's own back without. Off until a mod sets Seed; it calls Poll
    // each frame (it applies once per seed change, when the game's providers are up). A mod's
    // own item code (2026-11-05, its -stra seed flag), in the kit since 2026-11-20 for another mod.
    public static class SnesCommandWeapons
    {
        public static Func<string> SeedKey = () => "";                  // the active seed's id ("": none)
        public static Func<string, int[]> Seed = command => null;       // "runic" / "bushido" -> content ids, or null
        public static string Tag = "[kit]";
        public static string Last = "";

        static string appliedFor;
        static int frames;
        static readonly Dictionary<string, int[]> original = new Dictionary<string, int[]>();   // the game's own

        // what a command's list should be: the seed's, else the game's own
        public static int[] Want(int[] gameOwn, int[] seed) => seed ?? gameOwn;

        static Il2CppSystem.Collections.Generic.List<int> GameList(string command)
        {
            var pm = Serial.ProviderManager.Instance;
            if (pm == null) return null;
            return command switch
            {
                "runic" => pm.BlockMagicSwordProvider?.serialData?.TryCast<Serial.FF6.Management.BlockMagicSwordData>()?.ValidWeaponContentId,
                "bushido" => pm.KillingSwordProvider?.serialData?.TryCast<Serial.FF6.Management.KillingSwordData>()?.ValidWeaponContentId,
                _ => null,
            };
        }

        // A fixed table can require the expected contents before replacing a list.
        public static CommandWeaponListResult Replace(string command, int[] replacement, int[] expected, out int[] previous)
        {
            var list = GameList(command);
            previous = list == null ? null : Snapshot(list);
            return list == null ? CommandWeaponListResult.Unavailable : Replace(list, previous, replacement, expected);
        }

        static int[] Snapshot(Il2CppSystem.Collections.Generic.List<int> list) =>
            Enumerable.Range(0, list.Count).Select(i => list[i]).OrderBy(x => x).ToArray();

        static CommandWeaponListResult Replace(Il2CppSystem.Collections.Generic.List<int> list, int[] previous,
                                               int[] replacement, int[] expected = null)
        {
            if (replacement == null || previous.SequenceEqual(replacement.OrderBy(x => x)))
                return CommandWeaponListResult.Unchanged;
            if (expected != null && !previous.SequenceEqual(expected.OrderBy(x => x)))
                return CommandWeaponListResult.Unexpected;
            list.Clear();
            foreach (var id in replacement) list.Add(id);
            return CommandWeaponListResult.Replaced;
        }

        // every second or so (a mod's per-frame Update): applies once per seed change
        public static void Poll()
        {
            if (++frames % 60 != 0) return;
            try { Apply(); }
            catch (Exception e) { Hooks.WarnOnce("command-weapons", e); }
        }

        // false while the game's providers aren't up (try again later)
        public static bool Apply()
        {
            var key = SeedKey() ?? "";
            if (key == appliedFor) return true;
            var notes = new List<string>();
            foreach (var command in new[] { "runic", "bushido" })
            {
                var list = GameList(command);
                if (list == null) return false;
                var now = Snapshot(list);
                if (!original.ContainsKey(command)) original[command] = now;
                var want = Want(original[command], key != "" ? Seed(command) : null);
                var change = Replace(list, now, want);
                notes.Add(change == CommandWeaponListResult.Replaced ? $"{command}: {now.Length} -> {want.Length}" : $"{command}: {now.Length}");
            }
            appliedFor = key;
            Last = string.Join("; ", notes);
            Kit.Info($"{Tag} Runic/Bushido weapons: {Last}");
            return true;
        }
    }
}
