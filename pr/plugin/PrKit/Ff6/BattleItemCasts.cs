using System;
using System.Collections.Generic;
using HarmonyLib;
using Last.Battle;
using Last.Data.Master;
using Last.Data.User;
using ItemList = Il2CppSystem.Collections.Generic.List<Last.Data.User.OwnedItemData>;

namespace PrKit.Ff6
{
    // Tools and scrolls that also cast a spell from the battle's Item list (SNES item byte 0 bit 5), as rods and some
    // shields do. The remaster's `item` rows can't say what using one casts, its armor rows can (trigger_ability_id,
    // destroy_rate). So the item keeps its own row, which Tools and Throw read, and the Item list offers a twin: an
    // armor row with the item's name (tools/item_identity.py, usable_twin). The game then casts, and rolls whether it
    // breaks, as for any armor; a broken twin takes one of the item.
    public static class BattleItemCasts
    {
        const int ItemCommand = 3;
        static Func<IReadOnlyDictionary<int, int>> twins;
        static int command;
        static IntPtr battle;

        sealed class Offered { public OwnedItemData Twin; public int Seen; }
        static readonly Dictionary<int, Offered> offered = new Dictionary<int, Offered>();   // by the item's content id

        // twinOf: item content id -> its twin's content id; null or empty: the game's own list
        public static bool Apply(Harmony harmony, Func<IReadOnlyDictionary<int, int>> twinOf)
        {
            if (!Game.Require(PrGame.FF6)) return false;
            twins = twinOf;
            return new HookGroup(harmony, typeof(BattleItemCasts), "spells cast from the battle Item list")
                .Add(typeof(Last.Management.ItemFilters), "GetBattleUseItems", postfix: nameof(Opened))
                .Add(typeof(Last.UI.KeyInput.BattleItemInfomationController), "SetData", prefix: nameof(Shown))
                .Add(typeof(Last.UI.Touch.BattleItemInfomationController), "SetData", prefix: nameof(Shown), optional: true)
                .Add(typeof(FixedStatusInfo), "UseItem", prefix: nameof(Used))
                .Apply().Success;
        }

        // The list is built (GetBattleUseItems), sorted by the inventory's order, then shown (SetData).
        public static void Opened(Command selectCommand) => command = selectCommand?.Id ?? 0;

        public static void Shown(ItemList itemList)
        {
            int shown = command;
            command = 0;
            try
            {
                var map = shown == ItemCommand && itemList != null ? twins?.Invoke() : null;
                if (map == null || map.Count == 0) return;
                var have = BattlePlugManager.Instance()?.FixedStatusInfo?.GetItemData();
                if (have == null) return;
                if (have.Pointer != battle) { battle = have.Pointer; offered.Clear(); }
                foreach (var item in have)
                {
                    if (item == null || !map.TryGetValue(item.ContentId, out int twin)) continue;
                    var o = Offer(item, twin);
                    if (o != null && o.Twin.Count > 0) itemList.Add(o.Twin);
                }
            }
            catch (Exception e) { Hooks.WarnOnce("battle-item-casts.list", e); }
        }

        // One twin per item and battle: the game counts a queued use on it (Count - 1 until the act runs). What the
        // item itself lost since the list was last open (a thrown scroll), the twin loses too.
        static Offered Offer(OwnedItemData item, int twin)
        {
            if (!offered.TryGetValue(item.ContentId, out var o))
            {
                var content = MasterManager.Instance?.GetData<Content>(twin);
                if (content == null) return null;
                o = offered[item.ContentId] = new Offered { Twin = new Last.Management.OwnedItemClient().CreateOwnedItem(content, item.Count), Seen = item.Count };
            }
            o.Twin.Count = InStep(o.Twin.Count, item.Count, o.Seen);
            o.Seen = item.Count;
            return o;
        }

        public static int InStep(int twin, int item, int seen) => Math.Max(0, twin + item - seen);

        // The battle's record of what was used up: the item, not its twin.
        public static void Used(FixedStatusInfo __instance, ref OwnedItemData __0)
        {
            try
            {
                if (__0 == null || offered.Count == 0) return;
                foreach (var pair in offered)
                {
                    if (pair.Value.Twin.ContentId != __0.ContentId) continue;
                    var item = __instance.GetItemData(pair.Key);
                    if (item == null) return;
                    item.Count = Math.Max(0, item.Count - 1);
                    pair.Value.Seen = item.Count;
                    __0 = item;
                    return;
                }
            }
            catch (Exception e) { Hooks.WarnOnce("battle-item-casts.used", e); }
        }
    }
}
