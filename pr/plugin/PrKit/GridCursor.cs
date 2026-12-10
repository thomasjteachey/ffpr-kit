using System;
using System.Collections.Generic;
using HarmonyLib;
using Cursor = Last.UI.Cursor;

namespace PrKit
{
    // Down onto a shorter last row of a grid list. The PR's grid lists move Down with
    // Cursor.SkipNextIndex(count, skipCount = the columns, isEndPoint false, isLoop false): when the entry
    // under the cursor doesn't exist the cursor stays where it was (decompiled
    // tools/decomp/rage_down*: the battle ability list's Down passes 3 and false/false; its page skip
    // passes 12 and isEndPoint true, which lands on the last entry). So a last row with fewer entries
    // than the cursor's column can't be reached with Down at all (a battle list of 3k+1 or 3k+2
    // entries: only Left/Right wrapping or the page skip get there).
    //
    // With Apply, a Down that would stay put while a later row exists lands on the list's last entry
    // instead (isEndPoint for that call), as grid menus usually do. A Down on the last row, a
    // looping list and the page skips are as the game has them. The same method moves the field
    // menus' grids, so they get it too. Shared by every Last.* game (the method is the same in all
    // three SNES-era PRs).
    public static class GridCursor
    {
        static bool applied;
        public static string Last = "";   // the last Down this changed (harness)

        public static void Apply(Harmony h)
        {
            if (applied) return;
            applied = true;
            Hooks.Patch(h, typeof(Cursor), "SkipNextIndex", typeof(GridCursor), prefix: nameof(SkipNext_Prefix));
            Harness.Register("gridcursor", Check, "gridcursor: Down onto a shorter last row (a test cursor through the " +
                "game's own Cursor.SkipNextIndex) and the index of every cursor on screen");
        }

        // the rule: a move of `skip` from `index` past the end, with a later row: to the last entry
        public static bool ToLastEntry(int index, int count, int skip) =>
            skip > 1 && count > 0 && index >= 0 && index + skip >= count && index / skip < (count - 1) / skip;

        public static void SkipNext_Prefix(Cursor __instance, int count, int skipCount, ref bool isEndPoint, bool isLoop)
        {
            try
            {
                if (isEndPoint || isLoop || __instance == null) return;
                int index = __instance.Index;
                if (!ToLastEntry(index, count, skipCount)) return;
                isEndPoint = true;
                Last = $"Down from {index} of {count} ({skipCount} a row) -> last entry {count - 1}";
                Hooks.NoteOnce("grid-cursor", () => "[kit] Down onto a shorter last row (GridCursor): " + Last);
            }
            catch (Exception e) { Hooks.WarnOnce("grid-cursor", e); }
        }

        // the game's own SkipNextIndex on a test cursor: 3 a row, 10 entries (a last row of one)
        static string Check(string[] a)
        {
            var lines = new List<string>();
            var go = new UnityEngine.GameObject("PrKit.GridCursor test");
            try
            {
                var c = go.AddComponent<Cursor>();
                foreach (var (from, want) in new[] { (7, 9), (8, 9), (6, 9), (4, 7), (9, 9) })
                {
                    c.Index = from;
                    c.SkipNextIndex(null, 10, 3, false, false);
                    lines.Add($"{from}->{c.Index}{(c.Index == want ? "" : $" (want {want}) FAILED")}");
                }
                c.Index = 7;
                c.SkipNextIndex(null, 10, 12, true, false);   // a page skip, as the game has it
                lines.Add($"page 7->{c.Index}{(c.Index == 9 ? "" : " (want 9) FAILED")}");
            }
            catch (Exception e) { lines.Add($"FAILED: {e.GetType().Name}: {e.Message}"); }
            finally { UnityEngine.Object.Destroy(go); }
            var shown = new List<string>();
            try
            {
                foreach (var c in UnityEngine.Object.FindObjectsOfType<Cursor>())
                    if (c != null && c.gameObject.activeInHierarchy && c.name != "PrKit.GridCursor test")
                        shown.Add($"{c.name}:{c.Index}");
            }
            catch (Exception e) { shown.Add($"FAILED: {e.Message}"); }
            return $"gridcursor: test {string.Join(" ", lines)}; last: {(Last == "" ? "-" : Last)}; cursors [{string.Join(" ", shown)}]";
        }
    }
}
