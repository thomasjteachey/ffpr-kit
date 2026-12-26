using System;
using System.Linq;
using HarmonyLib;
using Last.Battle;
using Last.Battle.Function;

namespace PrKit.Ff6
{
    // What a fighter in Magitek armor does when the game picks for it: auto-battle, confusion or berserk, and a Mimic of
    // a plain attack. The game makes a Fight into ability 218 (Fire Beam) there, by its number in the code. A mod with
    // another attack in that slot names its own.
    public static class MagitekStrike
    {
        public const int Vanilla = 218;

        static readonly (Type Type, string Method)[] Sites =
        {
            (typeof(ActSelectAuto), "CreateFightActData"),
            (typeof(BattleActData), "FixFightActData"),
            (typeof(BattleImpersonationFunctionFF6), "CreateFightActData"),
        };

        public static int Now { get; private set; } = Vanilla;

        // Null when the game picks `ability` now, else why it keeps the one it had.
        public static string Set(int ability)
        {
            if (!Game.Require(PrGame.FF6)) return "not FF VI";
            var methods = Sites.Select(s => (s.Type, s.Method, Found: AccessTools.Method(s.Type, s.Method))).ToList();
            foreach (var m in methods)
            {
                if (m.Found == null) return $"{m.Type.Name}.{m.Method} not found";
                if (NativeLiterals.Find(m.Found, Vanilla, 1, out var why) == null) return why;
            }
            foreach (var m in methods)
            {
                var why = NativeLiterals.Set(m.Found, Vanilla, ability, 1);
                if (why != null) return why;
            }
            Now = ability;
            return null;
        }
    }
}
