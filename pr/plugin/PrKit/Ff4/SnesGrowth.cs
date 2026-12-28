#if PRKIT_PORTS
using System;
using System.Collections.Generic;
using HarmonyLib;
using Il2CppInterop.Runtime.InteropTypes.Arrays;
using Last.Battle.Function;
using Last.Data;
using Last.Management;

namespace PrKit.Ff4
{
    // Items that raise more of a character's numbers for good than the remaster's row can say (it has one function an item).
    // "growth" of the port's "ff4_battle": {"<content>": {"stats": ["Power", "Vitality"..], "add": 1, "most": 255}}
    // The row's own function (its HP or MP) stays the game's; these come with it. A fight uses the item through its function,
    // the menu by the bag's own way (OwnedItemClient.UseFunction).
    public static class SnesGrowth
    {
        static readonly Dictionary<int, (string[] Stats, int Add, int Most)> items = new Dictionary<int, (string[], int, int)>();

        public static string Apply(Harmony h)
        {
            foreach (var (content, r) in SnesBattle.Rows("growth"))
                items[content] = (SnesBattle.Texts(r, "stats"), SnesBattle.Number(r, "add", 1), SnesBattle.Number(r, "most", 255));
            if (items.Count == 0) return "none";
            return $"{new HookGroup(h, typeof(SnesGrowth), "FF IV items that raise numbers").Add(typeof(PersistanceParameterFixedFunction), "UpdateParameter", postfix: nameof(Used_Postfix)).Add(typeof(OwnedItemClient), "UseFunction", postfix: nameof(Menu_Postfix), args: new[] { typeof(int), typeof(Il2CppStructArray<int>) }).Apply()}; {items.Count} items";
        }

        public static void Used_Postfix(PersistanceParameterFixedFunction __instance)
        {
            try { Raise(__instance.item?.ContentId ?? 0, __instance.target?.TryCast<PlayerCharacterParameter>()); }
            catch (Exception e) { Hooks.WarnOnce("ff4 item growth", e); }
        }

        public static void Menu_Postfix(int contentId, Il2CppStructArray<int> targetIds)
        {
            try
            {
                if (targetIds == null || !items.ContainsKey(contentId)) return;
                foreach (int id in targetIds)
                    foreach (var c in UserDataManager.Instance().OwnedCharacterList)
                        if (c != null && c.Id == id) Raise(contentId, c.Parameter?.TryCast<PlayerCharacterParameter>());
            }
            catch (Exception e) { Hooks.WarnOnce("ff4 item growth in the menu", e); }
        }

        static void Raise(int content, PlayerCharacterParameter who)
        {
            if (who == null || !items.TryGetValue(content, out var grows)) return;
            foreach (string stat in grows.Stats)
            {
                var (own, more) = (AccessTools.Property(typeof(CharacterParameterBase), "Base" + stat), AccessTools.Property(typeof(PlayerCharacterParameter), "Addtional" + stat));
                int before = (int)more.GetValue(who), now = (int)own.GetValue(who) + before;
                if (now < grows.Most) more.SetValue(who, before + Math.Min(grows.Add, grows.Most - now));
            }
            Kit.Info($"[ff4battle] item {content} raises {string.Join(", ", grows.Stats)} by {grows.Add}");
        }
    }
}
#endif
