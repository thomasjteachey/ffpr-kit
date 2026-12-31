using System;
using System.Collections.Generic;
using System.Linq;
using HarmonyLib;
using Last.Data.User;
using Last.Management;
using Il2CppItems = Il2CppSystem.Collections.Generic.IEnumerable<Last.Data.User.OwnedItemData>;

namespace PrKit.Ff6
{
    // What the equipment menu's Optimize, and a scene that dresses somebody, puts on. The game goes by attack and defense
    // alone. A mod's SNES menu code can go by a list of its own, the best item first, and has a list of what it never puts on
    // (tools/optimum_order.py reads both). The game takes the first fitting item of ItemFilters.GetEquipItems, which has the
    // strongest first: while it optimizes, that answer is in the mod's order.
    public static class OptimumOrder
    {
        static Dictionary<int, int> rank;      // content id -> place, the lowest first
        static HashSet<int> never;
        static Func<bool> active;
        static int optimizing;

        public static void Apply(Harmony h, IReadOnlyDictionary<int, int> places, IEnumerable<int> notPutOn, string tag, Func<bool> isActive)
        {
            if (rank != null) return;
            rank = new Dictionary<int, int>(places);
            never = new HashSet<int>(notPutOn);
            active = isActive;
            if (rank.Count == 0 && never.Count == 0) return;
            bool ok = Hooks.Patch(h, typeof(ItemFilters), "GetEquipItems", typeof(OptimumOrder), postfix: nameof(Items_Postfix));
            foreach (var name in new[] { "SetStrongestEquip", "SetStrongestEquipNonAccessories" })
                ok &= Hooks.Patch(h, typeof(OwnedCharacterClient), name, typeof(OptimumOrder), prefix: nameof(Begin), finalizer: nameof(End), args: new[] { typeof(int) });
            Kit.Info($"{tag} Optimize goes by the mod's own list: {rank.Count} items in order, {never.Count} never{(ok ? "" : " (a hook failed)")}");
        }

        public static void Begin() => optimizing++;
        public static void End() { if (optimizing > 0) optimizing--; }

        internal static IEnumerable<T> Sorted<T>(IEnumerable<T> items, Func<T, int> id, IReadOnlyDictionary<int, int> places, ISet<int> notPutOn) =>
            items.Where(i => !notPutOn.Contains(id(i))).OrderBy(i => places.TryGetValue(id(i), out int at) ? at : int.MaxValue);   // (OrderBy keeps the game's order for the rest)

        public static void Items_Postfix(ref Il2CppItems __result)
        {
            if (optimizing == 0 || __result == null || active?.Invoke() == false) return;
            try
            {
                var sorted = new Il2CppSystem.Collections.Generic.List<OwnedItemData>();
                foreach (var item in Sorted(Il2CppSystem.Linq.Enumerable.ToArray(__result).Where(i => i != null), i => i.ContentId, rank, never)) sorted.Add(item);
                __result = sorted.Cast<Il2CppItems>();
            }
            catch (Exception e) { Hooks.WarnOnce("optimum-order", e); }
        }
    }
}
