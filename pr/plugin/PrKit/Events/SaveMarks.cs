#if PRKIT_PORTS   // the SNES port hosts' parts (FF IV-VI builds: PrKit.props)
using System;
using System.Collections.Generic;
using System.IO;
using HarmonyLib;
using Last.Management;
using Last.UI;

namespace PrKit.Events
{
    // Words beside a file of the save list by the event switches saved with it: a mod's New Game+. The package tells them,
    //   "save_mark": {"switches": [<any of these on>..], "says": "New Game+"}
    // and the switches come from the file's own event state (SnesEventRunner.Persist). Harness: `savemark <slot>`.
    public static class SaveMarks
    {
        static int[] switches = Array.Empty<int>();
        static string says = "";
        static bool applied;
        static readonly Dictionary<int, (DateTime At, bool On)> read = new Dictionary<int, (DateTime, bool)>();

        public static void Apply(Harmony h, SnesEventPackage package)
        {
            if (package?.SaveMark is not { } mark) return;
            (switches, says) = mark;
            if (applied) return;
            applied = true;
            var report = new HookGroup(h, typeof(SaveMarks), "save marks")
                .Add(typeof(Last.UI.KeyInput.SaveListController), "SetContentData", postfix: nameof(Key_Postfix))
                .Add(typeof(Last.UI.Touch.SaveListController), "SetContentData", postfix: nameof(Touch_Postfix), optional: true).Apply();
            Kit.Info($"[save marks] {report}: \"{says}\" by {string.Join(" or ", switches)}");
            Harness.Register("savemark", (a, tick) => a.Length > 0 && int.TryParse(a[0], out int slot) ? $"save mark {slot}: {(Marked(slot) ? says : "none")}" : "savemark <slot>",
                "savemark <slot>: the words the save list puts beside that file");
        }

        static bool Marked(int slot)
        {
            var path = SaveSidecars.PathFor(SnesEventRunner.Sidecar, slot);
            if (path == null || !File.Exists(path)) return false;
            var at = File.GetLastWriteTimeUtc(path);
            if (read.TryGetValue(slot, out var known) && known.At == at) return known.On;
            var state = new SnesEventState();
            bool on = state.Deserialize(File.ReadAllText(path)) && Array.Exists(switches, state.Bit);
            read[slot] = (at, on);
            return on;
        }

        // a file has a party in it, as the list itself tells one from an empty slot (a row's IsExistData is set by SetEmptyContent,
        // and only after this)
        static bool Holds(SaveSlotData slot) => slot.PartyList?.Count > 0;

        public static void Key_Postfix(Last.UI.KeyInput.SaveListController __instance, SaveSlotData __0, int __1)
        {
            try
            {
                var list = __instance.contentList;
                if (__0 == null || list == null || __1 < 0 || __1 >= list.Count) return;
                Mark(Holds(__0) && Marked(__0.Id), list[__1].view?.SlotNameText, list[__1].view?.SlotNumText);
            }
            catch (Exception e) { Hooks.WarnOnce("save marks", e); }
        }

        public static void Touch_Postfix(Last.UI.Touch.SaveListController __instance, SaveSlotData __0, int __1)
        {
            try
            {
                var list = __instance.contentList;
                if (__0 == null || list == null || __1 < 0 || __1 >= list.Count) return;
                Mark(Holds(__0) && Marked(__0.Id), list[__1].view?.SlotNameText, list[__1].view?.SlotNumText);
            }
            catch (Exception e) { Hooks.WarnOnce("save marks touch", e); }
        }

        // after the file's number, or after its name where it has none
        static void Mark(bool on, UnityEngine.UI.Text name, UnityEngine.UI.Text number)
        {
            var to = number != null && number.gameObject.activeSelf ? number : name;
            if (!on || to == null || to.text.EndsWith(says)) return;
            to.text += "  " + says;
        }
    }
}
#endif
