#if PRKIT_PORTS
using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json;
using HarmonyLib;
using Last.Data.Master;
using Last.Data.User;
using Last.Defaine;
using Last.Management;
using Last.Systems;
using Serial.Template.Management;

namespace PrKit
{
    // Who may equip, and use in battle, what his job forbids: the wearer of a cap, or a character from a point of the story on.
    // A port's combat.json asks for it:
    //   "any_gear": {"worn": [content..], "who": [{"character": 7, "when": <event switch>}],
    //                "users": {"<item row>": [character..]}}
    // The cap frees its wearer from his job's rule for every place but its own. Without it he keeps nothing his job forbids:
    // whatever takes it off takes that off too. users: an item the game gives to some alone in battle, for these as well.
    public static class AnyGear
    {
        public const string Setting = "any_gear";

        static readonly PortRule rule = new PortRule("any gear", Setting);
        static readonly HashSet<int> worn = new HashSet<int>();
        static readonly List<(int Character, int When)> who = new List<(int, int)>();
        static readonly Dictionary<int, HashSet<int>> users = new Dictionary<int, HashSet<int>>();
        static bool refitting;

        public static string State => rule.State;

        public static void Start(Harmony h) => rule.Start(() =>
        {
            if (CombatRules.PortSetting(Setting) is not { ValueKind: JsonValueKind.Object } data) return $"{Setting} is no object";
            worn.Clear();
            who.Clear();
            if (data.TryGetProperty("worn", out var list)) worn.UnionWith(list.EnumerateArray().Select(x => x.GetInt32()));
            if (data.TryGetProperty("who", out list))
                foreach (var x in list.EnumerateArray()) who.Add((x.GetProperty("character").GetInt32(), x.TryGetProperty("when", out var w) ? w.GetInt32() : -1));
            users.Clear();
            if (data.TryGetProperty("users", out list))
                foreach (var p in list.EnumerateObject()) users[int.Parse(p.Name)] = p.Value.EnumerateArray().Select(x => x.GetInt32()).ToHashSet();
            Kit.Info("[anygear] " + new HookGroup(h, typeof(AnyGear), "gear for anyone")
                .Add(typeof(JobInfomationProvider), "CanEquipped", postfix: nameof(May_Postfix), args: new[] { typeof(OwnedCharacterData), typeof(int) })
                .Add(typeof(ItemFilterProvider), "IsCharacterUsageRestrictions", postfix: nameof(Use_Postfix))
                .Add(typeof(OwnedCharacterClient), "SetEquip", postfix: nameof(Refit_Postfix), args: new[] { typeof(int), typeof(EquipSlotType), typeof(OwnedItemData) })
                .Add(typeof(OwnedCharacterClient), "SetStrongestEquip", postfix: nameof(Refit_Postfix))
                .Add(typeof(OwnedCharacterClient), "RemoveEquipOfTargetSlot", postfix: nameof(Refit_Postfix)).Apply());
            Harness.Register("anygear", a =>
            {
                var c = a.Length > 0 && int.TryParse(a[0], out int id) ? Member(id) : null;
                if (c == null) return "anygear: no such member";
                return $"anygear: character {c.characterStatusId} job {c.JobId}: {(Free(c) ? "anything" : "his job's gear")}; wears " +
                    string.Join(", ", Worn(c).Select(e => $"{e.Slot}={e.Item.ContentId}{(EquipUtility.CanEquipped(e.Item, c.JobId) ? "" : "*")}")) +
                    string.Concat(a.Skip(1).Select(int.Parse).Select(i => $"; content {i}: {(Serial.ProviderManager.Instance.JobInfomationProvider.CanEquipped(c, i) ? "yes" : "no")}"));
            }, "anygear <character> [content..]: whether he may equip anything, what he wears (* = his job forbids it), and beyond his job these");
            return null;
        });

        static OwnedCharacterData Member(int id)
        {
            var all = UserDataManager.Instance()?.OwnedCharacterList;
            if (all != null) foreach (var c in all) if (c != null && (c.Id == id || c.characterStatusId == id)) return c;
            return null;
        }

        static IEnumerable<(EquipSlotType Slot, OwnedItemData Item)> Worn(OwnedCharacterData c)
        {
            var found = new List<(EquipSlotType, OwnedItemData)>();
            if (c?.EquipmentData != null) foreach (var e in c.EquipmentData) if (e.Value != null) found.Add((e.Key, e.Value));
            return found;
        }

        static bool Free(OwnedCharacterData c, int content = 0) =>
            who.Any(w => w.Character == c.characterStatusId && (w.When < 0 || Events.SnesEventRunner.State?.Bit(w.When) == true)) ||
            Worn(c).Any(e => worn.Contains(e.Item.ContentId) && (content == 0 || Kind(content) != Kind(e.Item.ContentId)));

        // which kind of armor a content is: helmets, shields.. (0: none)
        static int Kind(int content) => Master.Get<Content>(content) is Content { TypeId: 3 } c ? Master.Get<Armor>(c.TypeValue)?.TypeId ?? 0 : 0;

        public static void May_Postfix(OwnedCharacterData target, int contentId, ref bool __result)
        {
            try { if (!__result && target != null && Free(target, contentId)) __result = true; }
            catch (Exception e) { Hooks.WarnOnce("any gear", e); }
        }

        public static void Use_Postfix(OwnedCharacterData user, OwnedItemData targetItem, ref bool __result)
        {
            try
            {
                if (__result || user == null || targetItem == null) return;
                __result = targetItem.TypeId == 1 ? users.TryGetValue(targetItem.ItemId, out var who) && who.Contains(user.characterStatusId) : Free(user);
            }
            catch (Exception e) { Hooks.WarnOnce("any gear in battle", e); }
        }

        public static void Refit_Postfix(OwnedCharacterClient __instance, int id)
        {
            if (refitting) return;
            refitting = true;
            try
            {
                var c = Member(id);
                if (c == null || Free(c)) return;
                foreach (var (slot, item) in Worn(c))
                {
                    if (__instance.IsEmptySlot(c, slot) || EquipUtility.CanEquipped(item, c.JobId)) continue;
                    __instance.RemoveEquipOfTargetSlot(id, slot);
                    Kit.Info($"[anygear] character {c.characterStatusId} may not wear content {item.ContentId}: off");
                }
            }
            catch (Exception e) { Hooks.WarnOnce("any gear off", e); }
            finally { refitting = false; }
        }
    }
}
#endif
