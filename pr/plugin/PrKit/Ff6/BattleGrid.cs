using System;
using System.Collections.Generic;
using Controller = Serial.FF6.UI.KeyInput.BattleQuantityAbilityInfomationController;

namespace PrKit.Ff6
{
    // Harness for GridCursor in FF VI's battle ability list (Magic, Lore, Rage, Dance...: 3 a row). The list's
    // Down counts its active entries (contentList) and moves the base class's selected cursor
    // (selectCursorList[selectCursorIndex]) by 3 (tools/decomp/rage_down2).
    //   battlegrid       the open list: entries, the cursor's index, whether it is on the last entry
    //   battlegrid prep  puts the cursor's index above a shorter last row (count - 3; the next Down then
    //                    has no entry straight below), so a "press down" after it tests the move
    public static class BattleGrid
    {
        public static void RegisterHarness() => Harness.Register("battlegrid", Command,
            "battlegrid [prep]: the battle ability list's entries and cursor index; prep: the cursor above a shorter last row");

        static string Command(string[] a)
        {
            try
            {
                Controller open = null;
                foreach (var c in UnityEngine.Object.FindObjectsOfType<Controller>())
                    if (c != null && c.gameObject.activeInHierarchy && c.contentList != null) { open = c; break; }
                if (open == null) return "battlegrid: error: no battle ability list open";
                int count = 0;
                foreach (var e in open.contentList) if (e != null && e.gameObject.activeSelf) count++;
                var cursors = open.selectCursorList;
                int at = open.selectCursorIndex;
                var cursor = cursors != null && at >= 0 && at < cursors.Count ? cursors[at] : null;
                if (cursor == null) return $"battlegrid: error: no cursor ({count} entries)";
                string did = "";
                if (a.Length > 0 && a[0] == "prep")
                {
                    if (count % 3 == 0 || count < 4) return $"battlegrid: error: {count} entries: no shorter last row";
                    cursor.Index = count - 3;
                    did = $"cursor set to {count - 3}; ";
                }
                return $"battlegrid: {did}{count} entries, {count % 3} in the last row; cursor {cursor.Index}, " +
                       $"on the last entry {cursor.Index == count - 1}; last move: {(GridCursor.Last == "" ? "-" : GridCursor.Last)}";
            }
            catch (Exception e) { return $"battlegrid: FAILED: {e.GetType().Name}: {e.Message}"; }
        }
    }
}
