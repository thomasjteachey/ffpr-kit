#if PRKIT_PORTS
using System.Linq;
using HarmonyLib;
using Last.Battle;

namespace PrKit.Ff4
{
    // The most one hit does. It is held in two places: 9999 is written into the damage calculator (every 9999 in the DLL's
    // battle code, 2026-12-27; the rest are names' and pictures' tables), and what is taken off the HP and shown goes through
    // CalcResult.GetValue, which stops at MAX_HIT_VALUE of game_constant_int.csv: the port tool writes that row
    // (ff4_battle.py). A heal is stopped by the maximum HP. All of them change or none.
    public static class SnesHitLimit
    {
        public const int Vanilla = 9999;

        static readonly (string Method, int Count)[] Sites = { ("PhysicalExecution", 1), ("MagicExecution", 2), ("ThrowExecution", 1) };

        public static int Now { get; private set; } = Vanilla;

        // Whoever sees every spell's result can hold the limit there, and gets the whole number: nothing cut at the limit
        // or at 16 bits.
        const int Open = 0xFFFFFF, SixteenBits = 0xFFFF, Clamps = 3;
        public static bool SpellsOpen { get; private set; }

        public static string OpenSpells()
        {
            var magic = AccessTools.Method(typeof(ClacExecuteFF4), "MagicExecution");
            if (NativeLiterals.Find(magic, SixteenBits, Clamps, out string why) == null || NativeLiterals.Find(magic, Vanilla, 2, out why) == null) return why;
            why = NativeLiterals.Set(magic, SixteenBits, Open, Clamps) ?? NativeLiterals.Set(magic, Vanilla, Open, 2);
            SpellsOpen = why == null;
            return why;
        }

        public static string Apply(int max)
        {
            if (max <= 0) return $"the game's own ({Now})";
            var methods = Sites.Select(s => (Method: AccessTools.Method(typeof(ClacExecuteFF4), s.Method), s.Count)).ToList();
            foreach (var (method, count) in methods)
                if (NativeLiterals.Find(method, Vanilla, count, out string why) == null) return "not changed: " + why;
            foreach (var (method, count) in methods)
                if (NativeLiterals.Set(method, Vanilla, max, count) is string why) return "failed: " + why;
            Now = max;
            return $"{max}";
        }
    }
}
#endif
