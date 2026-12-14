using System;
using System.Collections.Generic;
using HarmonyLib;
using Last.Data;
using Last.Defaine;
using Last.Management;

namespace PrKit.Seeds
{
    // A mod's own entries in the field's main menu (a randomizer's Track), above the game's Config entry.
    // How the game builds the menu (decompiled, tools/decomp/mainmenu): KeyInput
    // MainMenuController.CreateCommandMenu gives CommandMenuController.Initalize a list of
    // CommandMenuContentData (MenuCommandId, message key); a pick calls the controller's OnKeyAction ->
    // MainMenuController.OnCommandMenuKeyAction(id). Entries take ids from 100 up (no game entry has them);
    // an entry whose Wanted is false is left out (and taken out again: the list can be the menu's own, kept
    // between openings). Same types in every SNES-era Pixel Remaster.
    public static class FieldMenuEntry
    {
        public sealed class Entry
        {
            public int Id;
            public string Label, Key, MessageId;
            public Func<bool> Wanted = () => true;
            public Action Open;
        }

        public static string Tag = "[kit]";
        static readonly List<Entry> entries = new List<Entry>();
        static bool patched;
        public static int LastEntries = -1;       // tests: the menu's entry count after our change
        public static string LastAdded = "";      // tests: the labels added at the last opening

        // one more entry; the hooks go in with the first (Harmony h)
        public static Entry Add(Harmony h, string label, Action open, Func<bool> wanted = null)
        {
            var e = new Entry
            {
                Id = 100 + entries.Count, Label = label, Open = open, Wanted = wanted ?? (() => true),
                Key = $"MENU_PRKIT_FIELD_{entries.Count}", MessageId = $"MSG_PRKIT_FIELD_MENU_{entries.Count}",
            };
            entries.Add(e);
            if (!patched) Patch(h);
            return e;
        }

        static void Patch(Harmony h)
        {
            patched = true;
            var init = AccessTools.Method(typeof(Last.UI.CommandMenuController), "Initalize");
            var pick = AccessTools.Method(typeof(Last.UI.KeyInput.MainMenuController), "OnCommandMenuKeyAction");
            if (init != null)
                h.Patch(init, prefix: new HarmonyMethod(typeof(FieldMenuEntry), nameof(Initalize_Prefix)),
                              postfix: new HarmonyMethod(typeof(FieldMenuEntry), nameof(Initalize_Postfix)));
            // hook-audit: OnCommandMenuKeyAction's 4-byte body is shared with other setters; Pick_Prefix leaves every instance but a MainMenuController alone (Hooks.IsA)
            if (pick != null) h.Patch(pick, prefix: new HarmonyMethod(typeof(FieldMenuEntry), nameof(Pick_Prefix)));
            Kit.Info($"{Tag} field menu entries: {(init != null && pick != null ? "hooked" : "not found")}");
        }

        static Entry Find(int id) => entries.Find(e => e.Id == id);

        public static void Initalize_Prefix(Il2CppSystem.Collections.Generic.List<CommandMenuContentData> data)
        {
            try
            {
                if (data == null) return;
                var added = new List<string>();
                foreach (var e in entries)
                {
                    int ours = -1, config = -1;
                    for (int i = 0; i < data.Count; i++)
                    {
                        var c = data[i];
                        if (c == null) continue;
                        if ((int)c.Id == e.Id) ours = i;
                        if (config < 0 && c.Id == MenuCommandId.Config) config = i;
                    }
                    bool wanted;
                    try { wanted = e.Wanted(); } catch (Exception) { wanted = false; }
                    if (!wanted)
                    {
                        if (ours >= 0) data.RemoveAt(ours);
                        continue;
                    }
                    added.Add(e.Label);
                    if (ours >= 0) continue;
                    // menu text goes key -> message id (messageConclusionDictionary) -> text
                    var msg = MessageManager.Instance;
                    if (msg != null)
                    {
                        var conclusion = msg.messageConclusionDictionary;
                        if (conclusion != null) conclusion[e.Key] = e.MessageId;
                        if (msg.messageDictionary.ContainsKey(e.MessageId)) msg.messageDictionary[e.MessageId] = e.Label;
                        else msg.AddMessage(e.MessageId, e.Label);
                    }
                    var entry = new CommandMenuContentData((MenuCommandId)e.Id, e.Key);
                    if (config < 0) data.Add(entry); else data.Insert(config, entry);
                }
                LastEntries = data.Count;
                LastAdded = string.Join(", ", added);
            }
            catch (Exception ex) { Hooks.WarnOnce("field-menu", ex); }
        }

        static readonly HashSet<int> logged = new HashSet<int>();

        // the label again once the views exist (the menu looks Names up in a table our key may not be in)
        public static void Initalize_Postfix(Last.UI.CommandMenuController __instance)
        {
            try
            {
                var views = __instance?.contents;
                if (views == null) return;
                for (int i = 0; i < views.Count; i++)
                {
                    var v = views[i];
                    var e = v?.Data == null ? null : Find((int)v.Data.Id);
                    if (e == null || v.NameText == null) continue;
                    if (v.NameText.text != e.Label) v.NameText.text = e.Label;
                    if (logged.Add(e.Id)) Kit.Info($"{Tag} field menu: {e.Label} added");
                }
            }
            catch (Exception ex) { Hooks.WarnOnce("field-menu-label", ex); }
        }

        public static bool Pick_Prefix(Last.UI.KeyInput.MainMenuController __instance, MenuCommandId id)
        {
            // OnCommandMenuKeyAction's native body is shared with other setters: act only for the main menu
            if (!Hooks.IsA<Last.UI.KeyInput.MainMenuController>(__instance)) return true;
            return Pick((int)id);
        }

        // an entry picked in the main menu (false: handled here, the game skips its own)
        public static bool Pick(int id)
        {
            var e = Find(id);
            if (e == null) return true;
            try
            {
                Kit.Info($"{Tag} field menu: {e.Label} opening");
                e.Open?.Invoke();
            }
            catch (Exception ex) { Hooks.WarnOnce("field-menu-open", ex); }
            return false;
        }

        // tests: open an entry by its label as a pick would
        public static string OpenByLabel(string label)
        {
            var e = entries.Find(x => string.Equals(x.Label, label, StringComparison.OrdinalIgnoreCase));
            if (e == null) return $"no field menu entry {label} (entries: {string.Join(", ", entries.ConvertAll(x => x.Label))})";
            Pick(e.Id);
            return $"{e.Label} opened";
        }
    }
}
