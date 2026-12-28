using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Text.RegularExpressions;
using HarmonyLib;
using Last.Data.User;
using Last.Defaine.Audio;
using Last.Management;
using Last.UI;
using Last.UI.KeyInput;
using AbilityWindow = Serial.FF4.UI.KeyInput.AbilityWindowController;
using KeyHelpList = Il2CppSystem.Collections.Generic.List<Last.Management.KeyHelpIconManager.KeyHelpIconData>;
using MenuKey = Il2CppSystem.Input.Key;

namespace PrKit.Ff4
{
    // Where FF IV's menus open the detail page (DetailPage.cs): Select on a piece of gear in the Items menu, on its page there and
    // in the list of gear to put on, and on a spell in the Magic menu. What a page says is the port's data (detail_pages.json):
    //
    //   {"gear": {"<content id>": {"left": [[name, value]], "right": [...], "rows": [...], "notes": [...],
    //                              "who": [{"id": MSG_CHAR_NAME_ number, "name": "...", "form": "...", "on": [switches], "off": [...], "needs": switch}],
    //                              "live": 1 for a weapon whose attack the game moves (BattleTally): its row's own number shows}},
    //    "spells": {"<ability id>": {"rows": [...]}}}
    //
    //   DetailMenus.Install(harmony, file);     in the plugin's Load
    //   DetailPage.Tick();                      every frame
    public static class DetailMenus
    {
        const string HelpId = "MSG_PRKIT_DETAIL_PAGE";
        static readonly Dictionary<int, DetailPage.Page> spells = new();
        static readonly Dictionary<int, JsonElement> gear = new();
        static MainMenuController menu;
        static KeyHelpList lastHelp;
        static bool lastRemove, lastSort, hinted;
        static int pageHints;
        public static string Status = "none";

        public static string Install(Harmony harmony, string file)
        {
            if (!File.Exists(file)) return Status = "none";
            try
            {
                var root = JsonDocument.Parse(File.ReadAllText(file)).RootElement;
                foreach (var row in root.GetProperty("gear").EnumerateObject()) gear[int.Parse(row.Name)] = row.Value;
                foreach (var row in root.GetProperty("spells").EnumerateObject())
                {
                    var page = new DetailPage.Page();
                    Fill(page.Rows, row.Value, "rows");
                    spells[int.Parse(row.Name)] = page;
                }
            }
            catch (Exception e)
            {
                Kit.Warn($"[details] {Path.GetFileName(file)}: {e.Message}");
                return Status = "bad file";
            }
            DetailPage.Apply(harmony);
            Hooks.Patch(harmony, typeof(ItemWindowController), nameof(ItemWindowController.UpdateController), typeof(DetailMenus), prefix: nameof(Items_Prefix));
            Hooks.Patch(harmony, typeof(EquipmentWindowController), nameof(EquipmentWindowController.UpdateController), typeof(DetailMenus), prefix: nameof(Equip_Prefix));
            Hooks.Patch(harmony, typeof(AbilityWindow), nameof(AbilityWindow.UpdateController), typeof(DetailMenus), prefix: nameof(Magic_Prefix));
            Hooks.Patch(harmony, typeof(MainMenuController), nameof(MainMenuController.SetKeyHelp), typeof(DetailMenus),
                prefix: nameof(SetKeyHelp_Prefix), postfix: nameof(SetKeyHelp_Postfix));
            Harness.Register("detailpage", (a, tick) => $"{DetailPage.Describe()}; data {Status}; hint {(hinted ? "shown" : "none")}",
                "detailpage: the page about the thing under the hand (Select in the Items, Equipment and Magic menus): whether it is open and what it says");
            return Status = $"{gear.Count} pieces of gear, {spells.Count} spells";
        }

        static void Fill(List<(string, string)> to, JsonElement from, string name)
        {
            if (from.TryGetProperty(name, out var rows))
                foreach (var row in rows.EnumerateArray()) to.Add((row[0].GetString(), row[1].GetString()));
        }

        // --- the menus ----------------------------------------------------------------------------------------------------

        public static void Items_Prefix(ItemWindowController __instance)
        {
            if (!Hooks.IsA<ItemWindowController>(__instance)) return;
            try
            {
                var state = __instance.stateMachine?.Current;
                ItemListContentData item = null;
                if (state == ItemWindowController.State.Equipment) item = __instance.itemEquipController?.targetData;
                else if (state == ItemWindowController.State.UseSelect)
                {
                    var list = __instance.itemListController;
                    item = At(list?.dataList, list?.selectCursor?.Index ?? -1);
                }
                Offer(__instance, item?.contentId ?? 0, null, state == ItemWindowController.State.Equipment || state == ItemWindowController.State.UseSelect,
                    __instance.parentController);
            }
            catch (Exception e) { Hooks.WarnOnce("detail page items", e); }
        }

        public static void Equip_Prefix(EquipmentWindowController __instance)
        {
            if (!Hooks.IsA<EquipmentWindowController>(__instance)) return;
            try
            {
                bool on = __instance.stateMachine?.Current == EquipmentWindowController.State.Select;
                var list = on ? __instance.selectWindowController : null;
                var rows = list?.contentDataList;
                int at = list?.selectCursor?.Index ?? -1;
                Offer(__instance, rows != null && at >= 0 && at < rows.Count ? rows[at].contentId : 0, null, on, __instance.parentController);
            }
            catch (Exception e) { Hooks.WarnOnce("detail page equipment", e); }
        }

        public static void Magic_Prefix(AbilityWindow __instance)
        {
            if (!Hooks.IsA<AbilityWindow>(__instance)) return;
            try
            {
                bool on = __instance.stateMachine?.Current == AbilityWindow.State.UseList;
                var list = on ? __instance.listController : null;
                var rows = list?.AbilityList;
                int at = list?.selectCursor?.Index ?? -1;
                Offer(__instance, 0, rows != null && at >= 0 && at < rows.Count ? rows[at] : null, on, __instance.parentController);
            }
            catch (Exception e) { Hooks.WarnOnce("detail page magic", e); }
        }

        static ItemListContentData At(Il2CppSystem.Collections.Generic.IEnumerable<ItemListContentData> list, int index)
        {
            // the menu makes it as a List; walked through the interface, a List's own enumerator fails ("Collection was modified")
            var rows = list?.TryCast<Il2CppSystem.Collections.Generic.List<ItemListContentData>>();
            return rows != null && index >= 0 && index < rows.Count ? rows[index] : null;
        }

        // this frame's menu, whether it shows a list with pages, and what is under the hand
        static void Offer(UnityEngine.Component from, int content, OwnedAbility spell, bool listed, MainMenuController parent)
        {
            if (DetailPage.IsOpen) return;
            if (listed && !hinted && parent != null && lastHelp != null && parent.Pointer == menu?.Pointer) menu.SetKeyHelp(lastHelp, lastRemove, lastSort);
            if (!listed || !MenuKeys.Pressed(MenuKey.Select)) return;
            var page = spell != null ? Spell(spell) : Gear(content);
            if (page != null && DetailPage.Open(from, page)) AudioManager.Instance?.PlaySe(SystemSeDefine.ChoiceId, 0f, 0f, 0f);
        }

        // --- the pages ----------------------------------------------------------------------------------------------------

        static DetailPage.Page Spell(OwnedAbility spell)
        {
            if (spell.Ability == null || !spells.TryGetValue(spell.Ability.Id, out var page)) return null;
            page.Title = Plain(GameText.Get(spell.MesIdName));
            page.Text = Plain(GameText.Get(spell.MesIdDescription));
            return page;
        }

        static DetailPage.Page Gear(int content)
        {
            if (content <= 0 || !gear.TryGetValue(content, out var row)) return null;
            var item = Master.Get<Last.Data.Master.Content>(content);
            var page = new DetailPage.Page { Title = Plain(GameText.Get(item?.MesIdName)), FootTitle = "Can be equipped by" };
            Fill(page.Left, row, "left");
            Fill(page.Right, row, "right");
            if (row.TryGetProperty("live", out _) && item != null && Master.Get<Last.Data.Master.Weapon>(item.TypeValue) is { } weapon)
                for (int i = 0; i < page.Right.Count; i++) if (page.Right[i].Item1 == "Attack") page.Right[i] = ("Attack", weapon.Attack.ToString());
            Fill(page.Rows, row, "rows");
            if (row.TryGetProperty("notes", out var notes)) page.Notes.AddRange(notes.EnumerateArray().Select(n => n.GetString()));
            var who = new List<(string Name, string Form)>();
            foreach (var one in row.GetProperty("who").EnumerateArray())
            {
                if (!Told(one)) continue;
                who.Add((NameOf(one.GetProperty("id").GetInt32(), one.GetProperty("name").GetString()),
                    one.TryGetProperty("form", out var form) ? form.GetString() : ""));
            }
            // both forms of one character: the name alone
            page.Foot = string.Join(", ", who.GroupBy(w => w.Name).Select(g => g.Count() > 1 || g.First().Form == "" ? g.Key : $"{g.Key} ({g.First().Form})"));
            if (page.Foot == "") page.Foot = "Nobody you know";
            return page;
        }

        static bool Told(JsonElement one)
        {
            bool Any(string name) => one.TryGetProperty(name, out var list) && list.EnumerateArray().Any(f => SnesBattle.Switch(f.GetInt32()));
            if (one.TryGetProperty("needs", out var needs) && !SnesBattle.Switch(needs.GetInt32())) return false;
            return (!one.TryGetProperty("on", out _) || Any("on")) && !Any("off");
        }

        // the name the player gave
        static string NameOf(int character, string otherwise)
        {
            var list = UserDataManager.Instance()?.GetOwnedCharactersClone(true);
            if (list != null)
                foreach (var one in list)
                    if (one?.characterStatus?.MesIdName == $"MSG_CHAR_NAME_{character:00}" && !string.IsNullOrEmpty(one.Name)) return one.Name;
            return otherwise;
        }

        static string Plain(string text) => Regex.Replace(text ?? "", "<[^>]*>", "").Trim();

        // --- the key hint -------------------------------------------------------------------------------------------------

        static bool Listed(MainMenuController main)
        {
            // only when the list itself asks: the menus' own Init sets the hints before the state's first update
            var items = main.GetComponentInChildren<ItemWindowController>();
            if (items?.stateMachine != null && items.stateMachine.Current is ItemWindowController.State.UseSelect or ItemWindowController.State.Equipment) return true;
            var equip = main.GetComponentInChildren<EquipmentWindowController>();
            if (equip?.stateMachine != null && equip.stateMachine.Current == EquipmentWindowController.State.Select) return true;
            var magic = main.GetComponentInChildren<AbilityWindow>();
            return magic?.stateMachine != null && magic.stateMachine.Current == AbilityWindow.State.UseList;
        }

        static KeyHelpList Copy(KeyHelpList from)
        {
            var to = new KeyHelpList();
            foreach (var row in from) to.Add(row);
            return to;
        }

        public static void SetKeyHelp_Prefix(MainMenuController __instance, ref KeyHelpList __0, bool __1, bool __2)
        {
            if (__0 == null || !Hooks.IsA<MainMenuController>(__instance)) return;
            try
            {
                menu = __instance;
                (lastHelp, lastRemove, lastSort) = (Copy(__0), __1, __2);    // (the menu empties its own list afterwards)
                hinted = false;
                if (!Listed(__instance)) return;
                var labels = MessageManager.Instance?.messageConclusionDictionary;   // a hint's label comes through here
                if (labels == null || !GameText.Set(HelpId, "Details")) return;
                labels[HelpId] = HelpId;
                var with = Copy(__0);
                with.Add(KeyHelpIconManager.CreateIconData(HelpId, false, new[] { MenuKey.Select }));
                __0 = with;
                hinted = true;
                pageHints = KeyHelpController.PageMaxCount;     // past that many the bar turns pages; there is room for one more
                KeyHelpController.PageMaxCount = pageHints + 1;
            }
            catch (Exception e) { Hooks.WarnOnce("detail page hint", e); }
        }

        public static void SetKeyHelp_Postfix()
        {
            if (pageHints > 0) KeyHelpController.PageMaxCount = pageHints;
            pageHints = 0;
        }
    }
}
