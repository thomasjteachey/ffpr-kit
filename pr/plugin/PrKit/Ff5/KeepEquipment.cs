using System;
using System.Collections.Generic;
using HarmonyLib;
using Last.Data.User;
using Last.Defaine;
using Last.Management;
using Last.Systems;
using Il2CppItems = Il2CppSystem.Collections.Generic.IEnumerable<Last.Data.User.OwnedItemData>;

namespace PrKit.Ff5
{
    // Equipment that stays on after a job or ability change (ReequipRules), and items the game's Optimal leaves alone.
    //
    // The game's own: leaving the ability menu after an ability that changes equipment, and always after a job change
    // (AbilityChangeController.callerCommandId Job), a box says what follows (ConfirmPopupInit), and its one button
    // (<ConfirmPopupInit>b__) runs OwnedCharacterClient.RemoveAllEquip or SetStrongestEquip by the Re-Equip setting, then
    // opens the Equip menu. Here that button takes off only what no longer fits, the box says so, and the setting's
    // "Remove All" reads as what it now does. Optimal still puts on the best after a job change.
    // SetStrongestEquip picks by attack or defence alone, cursed equipment included: NotOptimal names the content ids it
    // must never pick (the Equip menu's Optimal uses it too).
    public static class KeepEquipment
    {
        const int ReequipRow = 26;       // ConfigCommandType.Reequip
        static readonly HashSet<int> notOptimal = new HashSet<int>();
        static ReequipTexts texts;
        static bool deciding, jobChanged;
        static int optimizing;
        public static string LastChange { get; private set; } = "none yet";

        public static void Apply(Harmony h, ReequipTexts wording, IEnumerable<int> neverOptimal = null)
        {
            if (texts != null) return;
            texts = wording;
            if (neverOptimal != null) notOptimal.UnionWith(neverOptimal);
            Menu(h, typeof(Serial.FF5.UI.KeyInput.AbilityChangeController), nameof(KeyBox_Postfix), nameof(KeyAsk_Postfix), nameof(KeyButton_Prefix));
            Menu(h, typeof(Serial.FF5.UI.Touch.AbilityChangeController), nameof(TouchBox_Postfix), nameof(TouchAsk_Postfix), nameof(TouchButton_Prefix));
            var client = typeof(OwnedCharacterClient);
            Hooks.Patch(h, client, "RemoveAllEquip", typeof(KeepEquipment), prefix: nameof(RemoveAll_Prefix));
            Hooks.Patch(h, client, "SetStrongestEquip", typeof(KeepEquipment), prefix: nameof(Strongest_Prefix), finalizer: nameof(Strongest_Finalizer));
            if (notOptimal.Count > 0)
                Hooks.Patch(h, typeof(ItemFilters), "GetEquipItems", typeof(KeepEquipment), prefix: nameof(Candidates_Prefix));
            ConfigRows.Reword(h, ReequipRow, 0, texts.Setting, texts.SettingHelp);
            Harness.Register("reequip", Probe, "reequip [<PR character id>]: the Re-Equip setting, what the last job or ability change did, and what the character wears that doesn't fit");
        }

        static void Menu(Harmony h, Type menu, string box, string ask, string button)
        {
            Hooks.Patch(h, menu, "ConfirmPopupInit", typeof(KeepEquipment), postfix: box);
            Hooks.Patch(h, menu, "IsReplacementEquipAbility", typeof(KeepEquipment), postfix: ask);
            foreach (var m in AccessTools.GetDeclaredMethods(menu))
                if (m.Name.StartsWith("_ConfirmPopupInit_b__", StringComparison.Ordinal))
                {
                    Hooks.Patch(h, m, typeof(KeepEquipment), prefix: button, finalizer: nameof(Button_Finalizer));
                    return;
                }
            Kit.Warn($"[reequip] {menu.FullName}: the box's button not found");
        }

        // --- the menu, by keys and by touch: the two classes share only their names
        public static void KeyBox_Postfix(Serial.FF5.UI.KeyInput.AbilityChangeController __instance)
        {
            if (!Hooks.IsA<Serial.FF5.UI.KeyInput.AbilityChangeController>(__instance)) return;
            Box(__instance.GetTargetCharacterData(), __instance.callerCommandId, s => __instance.allConfirmPopup.Message = s);
        }

        public static void TouchBox_Postfix(Serial.FF5.UI.Touch.AbilityChangeController __instance)
        {
            if (!Hooks.IsA<Serial.FF5.UI.Touch.AbilityChangeController>(__instance)) return;
            Box(__instance.GetTargetCharacterData(), __instance.callerCommandId, s => __instance.allConfirmPopup.Message = s);
        }

        public static void KeyAsk_Postfix(Serial.FF5.UI.KeyInput.AbilityChangeController __instance, ref bool __result)
        {
            if (Hooks.IsA<Serial.FF5.UI.KeyInput.AbilityChangeController>(__instance)) Ask(__instance.GetTargetCharacterData(), ref __result);
        }

        public static void TouchAsk_Postfix(Serial.FF5.UI.Touch.AbilityChangeController __instance, ref bool __result)
        {
            if (Hooks.IsA<Serial.FF5.UI.Touch.AbilityChangeController>(__instance)) Ask(__instance.GetTargetCharacterData(), ref __result);
        }

        public static void KeyButton_Prefix(Serial.FF5.UI.KeyInput.AbilityChangeController __instance)
        {
            if (Hooks.IsA<Serial.FF5.UI.KeyInput.AbilityChangeController>(__instance)) Decide(__instance.callerCommandId);
        }

        public static void TouchButton_Prefix(Serial.FF5.UI.Touch.AbilityChangeController __instance)
        {
            if (Hooks.IsA<Serial.FF5.UI.Touch.AbilityChangeController>(__instance)) Decide(__instance.callerCommandId);
        }

        public static void Button_Finalizer() => deciding = false;

        static void Decide(MenuCommandId from) { deciding = true; jobChanged = from == MenuCommandId.Job; }

        static bool Optimal => SystemConfig.Instance()?.ReequipMode == global::Last.Defaine.User.ReequipMode.MostPowerful;

        static void Box(OwnedCharacterData who, MenuCommandId from, Action<string> say)
        {
            try
            {
                if (ReequipRules.PutsOnTheBest(Optimal, from == MenuCommandId.Job)) return;   // the game's own line says so
                say(Misfits(who).Count > 0 ? texts.SomeComesOff : texts.AllStays);
            }
            catch (Exception e) { Hooks.WarnOnce("reequip.box", e); }
        }

        static void Ask(OwnedCharacterData who, ref bool result)
        {
            try { result = ReequipRules.Asks(result, result ? Misfits(who).Count : 0); }
            catch (Exception e) { Hooks.WarnOnce("reequip.ask", e); }
        }

        // --- what the button runs
        public static bool RemoveAll_Prefix(OwnedCharacterClient __instance, int __0) => !Keep(__instance, __0);

        public static bool Strongest_Prefix(OwnedCharacterClient __instance, int __0)
        {
            if (Keep(__instance, __0)) return false;
            optimizing++;
            return true;
        }

        public static void Strongest_Finalizer(bool __runOriginal) { if (__runOriginal && optimizing > 0) optimizing--; }

        // true: only the misfits came off, and the game's own change is skipped
        static bool Keep(OwnedCharacterClient client, int id)
        {
            if (!deciding) return false;
            deciding = false;
            try
            {
                if (ReequipRules.PutsOnTheBest(Optimal, jobChanged)) { LastChange = $"{id}: the best put on"; return false; }
                var off = new List<string>();
                // one at a time: what still fits can depend on the other hand
                for (int guard = 0; guard < 6; guard++)
                {
                    var misfits = Misfits(ById(id));
                    if (misfits.Count == 0) break;
                    off.Add($"{misfits[0].Slot} {misfits[0].Content}");
                    client.RemoveEquipOfTargetSlot(id, misfits[0].Slot);
                }
                LastChange = $"{id}: " + (off.Count == 0 ? "all kept" : "off " + string.Join(", ", off));
                Kit.Info("[reequip] " + LastChange);
                return true;
            }
            catch (Exception e) { Hooks.WarnOnce("reequip.keep", e); return false; }
        }

        static OwnedCharacterData ById(int id)
        {
            var all = UserDataManager.Instance()?.OwnedCharacterList;
            if (all != null)
                foreach (var c in all)
                    if (c != null && c.Id == id) return c;
            return null;
        }

        static List<(EquipSlotType Slot, int Content)> Misfits(OwnedCharacterData who)
        {
            var bad = new List<(EquipSlotType, int)>();
            var worn = who?.EquipmentData;
            if (worn == null) return bad;
            var client = new OwnedCharacterClient();
            var jobs = Serial.ProviderManager.Instance?.JobInfomationProvider;
            var arm = who.GetDominantArm();
            for (int k = (int)EquipSlotType.Slot1; k <= (int)EquipSlotType.Slot6; k++)
            {
                var slot = (EquipSlotType)k;
                if (!worn.ContainsKey(slot) || client.IsEmptySlot(who, slot)) continue;
                var item = worn[slot];
                if (item?.PartsGroup == null) continue;
                bool place = EquipUtility.IsEquipSlot(item.PartsGroup, slot, arm, who.HasTwoSwordStyle);
                bool job = EquipUtility.CanEquipped(item, who.JobId);
                if (!ReequipRules.Fits(place, job, !job && jobs != null && jobs.CanEquipped(who, item.ContentId))) bad.Add((slot, item.ContentId));
            }
            return bad;
        }

        // --- the game's Optimal: the items it may choose from
        public static void Candidates_Prefix(ref Il2CppItems __0)
        {
            if (optimizing == 0 || __0 == null) return;
            try
            {
                var kept = new Il2CppSystem.Collections.Generic.List<OwnedItemData>();
                var all = Il2CppSystem.Linq.Enumerable.ToArray(__0);
                foreach (var item in all)
                    if (item != null && !notOptimal.Contains(item.ContentId)) kept.Add(item);
                __0 = kept.Cast<Il2CppItems>();
            }
            catch (Exception e) { Hooks.WarnOnce("reequip.optimal", e); }
        }

        static string Probe(string[] a)
        {
            var s = $"reequip: setting {(Optimal ? "Optimal" : texts.Setting)}; last change {LastChange}";
            if (a.Length == 0 || !int.TryParse(a[0], out int id)) return s;
            var who = ById(id);
            if (who == null) return s + $"; no character {id}";
            var worn = new List<string>();
            for (int k = 1; k <= 6; k++)
            {
                var slot = (EquipSlotType)k;
                worn.Add(who.EquipmentData != null && who.EquipmentData.ContainsKey(slot) && who.EquipmentData[slot] != null
                    ? who.EquipmentData[slot].ContentId.ToString() : "-");
            }
            return s + $"; {who.Name} job {who.JobId} wears {string.Join(" ", worn)}, misfits {string.Join(", ", Misfits(who).ConvertAll(m => $"{m.Slot} {m.Content}"))}";
        }
    }
}
