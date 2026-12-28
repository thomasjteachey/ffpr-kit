using System.Collections.Generic;
using System.Linq;

namespace PrKit.Ff6
{
    // The order of an ability list by the abilities' sort ids (AbilitySort.KeepOrder; game-free, PrKit.Tests). A null is an
    // empty place the player left in a list of their own.
    public static class AbilityOrder
    {
        public static bool InOrder(IReadOnlyList<int?> sortIds)
        {
            for (int i = 0; i < sortIds.Count; i++)
                if (sortIds[i] == null || i > 0 && sortIds[i] < sortIds[i - 1]) return false;
            return true;
        }

        // the places of the entries in sort order; entries with the same sort id keep theirs
        public static List<int> Order(IReadOnlyList<int?> sortIds) =>
            Enumerable.Range(0, sortIds.Count).OrderBy(i => sortIds[i] ?? int.MaxValue).ThenBy(i => i).ToList();
    }
}
