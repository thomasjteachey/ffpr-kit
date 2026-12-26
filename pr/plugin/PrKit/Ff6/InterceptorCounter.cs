using HarmonyLib;
using Last.Battle;

namespace PrKit.Ff6
{
    // Interceptor's counter. After a block the game has him strike back one time in two, with ability 226 (Takedown) or
    // 227 (Wild Fang) by their numbers in ActSelectWildFang.CheckInterceptorCounterOccurrence. A mod whose game has him
    // use other attacks names them; the rows are the mod's own (ability type 621, as the game's two).
    public static class InterceptorCounter
    {
        public const int Takedown = 226, WildFang = 227;

        // Null when he counters with these now, else why he keeps the game's.
        public static string Set(int first, int second)
        {
            if (!Game.Require(PrGame.FF6)) return "not FF VI";
            var method = AccessTools.Method(typeof(ActSelectWildFang), "CheckInterceptorCounterOccurrence");
            if (method == null) return "ActSelectWildFang.CheckInterceptorCounterOccurrence not found";
            if (NativeLiterals.Find(method, Takedown, 1, out var why) == null) return why;
            if (NativeLiterals.Find(method, WildFang, 1, out why) == null) return why;
            return NativeLiterals.Set(method, Takedown, first, 1) ?? NativeLiterals.Set(method, WildFang, second, 1);
        }
    }
}
