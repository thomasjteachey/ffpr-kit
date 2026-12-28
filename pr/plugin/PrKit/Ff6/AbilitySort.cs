using System;
using System.Collections.Generic;
using System.Linq;
using HarmonyLib;
using Last.Data.User;
using Last.Management;
using Last.Defaine.Audio;
using Last.UI;
using Last.UI.KeyInput;
using UnityEngine;
using Key = Il2CppSystem.Input.Key;
using Window = Serial.FF6.UI.KeyInput.AbilityWindowController;
using CommandData = Serial.FF6.UI.KeyInput.AbilityWindowController.AbilityWindowCommandData;
using CommandList = Il2CppSystem.Collections.Generic.List<Serial.FF6.UI.KeyInput.AbilityWindowController.AbilityWindowCommandData>;

namespace PrKit.Ff6
{
    // Sort and rearrange on more of the field Abilities menu's lists. The PR offers its Sort window (by ID, learned order,
    // MP, name, or the player's own order) on the Magic list alone: AbilityWindowController.InitUseList shows the Sort
    // key help and UpdateUseList opens the window on the Shortcut key only when the list's command is Magic (Command.Id
    // 7), and never for Gogo (GogoAbilityProvider.IsGogo). Everything after that is the same for any list: the window
    // sorts the list's own command in the character's AbilityDictionary (OwnedCharacterClient.Sort) and the swap uses
    // the list's TargetCommand (decompiled tools/decomp/ability_rearrange, ability_rearrange2). A mod lists more commands
    // in Apply; for those lists this hook shows the same key help and opens the same window on the same key. Lists on
    // the special list (Command.AbilityGroupId 4) have no Sort window and are left alone. Added 2026-12-10.
    //
    // The window's choices are a fixed prefab list (OrderlyControllerBase.commandList: Type, Custom, Learned, MP up, MP
    // down, Name; InitializeCommands hides Name outside Japanese; decompile tools/decomp/ability_rearrange5). A mod may
    // give a command its own choices with Options(command, ...): when the window opens on that list only those show, in
    // that order, with Labels / Help as their text; Name sorts by the names the menu shows (the game's own Name sort
    // reads a Japanese reading order, so Sort runs as ID and this hook re-sorts). Magic's window is put back as it was.
    public static class AbilitySort
    {
        public const int Magic = 7, Lore = 17, Dance = 22, Rage = 23;   // the PR's command ids (command.csv)
        public const int StateSelectMagic = 2, StateOrderly = 6;   // AbilityWindowController.State
        static readonly HashSet<int> commands = new HashSet<int>();
        public static string Last = "";                           // the last list this hook opened the Sort window on

        public static IReadOnlyCollection<int> Commands => commands;

        // the Sort window's choices (the game's OrderlyType values)
        public enum Option { Id = 1, Custom = 2, Learned = 3, MpAscending = 4, MpDescending = 5, Name = 6 }

        static readonly Dictionary<int, Option[]> options = new Dictionary<int, Option[]>();

        // a command's choices in the Sort window, in order; a command without any keeps the game's list
        public static void Options(int command, params Option[] order) => options[command] = order;

        // the choices' names and help lines on a command with its own choices (a mod may replace them)
        public static readonly Dictionary<Option, string> Labels = new Dictionary<Option, string>
        {
            [Option.Id] = "ID", [Option.Name] = "Alphabetical", [Option.Learned] = "Learned", [Option.Custom] = "Custom",
            [Option.MpAscending] = "MP (Ascending)", [Option.MpDescending] = "MP (Descending)",
        };
        public static readonly Dictionary<Option, string> Help = new Dictionary<Option, string>
        {
            [Option.Id] = "Sort in the game's own order.", [Option.Name] = "Sort alphabetically.",
            [Option.Learned] = "Sort with the first learned first.", [Option.Custom] = "Select and arrange them yourself.",
            [Option.MpAscending] = "Sort with the lowest MP cost first.", [Option.MpDescending] = "Sort with the highest MP cost first.",
        };

        static int openCommand;          // the command whose own choices the Sort window shows now (0: the game's)
        static IntPtr popupPtr;          // the Sort window those choices were captured from
        static List<OrderlyCommandController> prefab;   // its choices as the game made them, and how they stood
        static List<Vector3> slots;
        static List<int> siblings;
        static List<bool> shown;

        public static void Apply(Harmony h, params int[] commandIds)
        {
            bool first = commands.Count == 0;
            foreach (int id in commandIds) if (id != Magic) commands.Add(id);
            if (!first || commands.Count == 0) return;
            Hooks.Patch(h, typeof(Window), "InitUseList", typeof(AbilitySort), postfix: nameof(Init_Postfix));
            Hooks.Patch(h, typeof(Window), "UpdateUseList", typeof(AbilitySort), postfix: nameof(Update_Postfix));
            Hooks.Patch(h, typeof(Window), "InitializeOrderly", typeof(AbilitySort), postfix: nameof(Orderly_Postfix));
            Hooks.Patch(h, typeof(OrderlyControllerBase), "SetDescriptionText", typeof(AbilitySort), postfix: nameof(Help_Postfix));
            Hooks.Patch(h, typeof(OwnedCharacterClient), "Sort", typeof(AbilitySort), prefix: nameof(Sort_Prefix), postfix: nameof(Sort_Postfix));
            Harness.Register("abilitysort", HarnessState, "abilitysort [<character id> <command id>]: the Abilities menu's " +
                "open list (command, state, the order shown) and the commands this hook sorts; with ids: that character's " +
                "stored order for the command (AbilityDictionary, then OwnedAbilityList)");
        }

        static CommandData Selected(CommandList list, int index) =>
            list != null && index >= 0 && index < list.Count ? list[index] : null;

        static bool Ours(CommandData d) => d?.CurrentCommand != null && commands.Contains(d.CurrentCommand.Id);

        static bool IsGogo(OwnedCharacterData c)
        {
            if (c == null) return false;
            var p = Serial.ProviderManager.Instance?.GogoAbilityProvider;
            return p != null && p.IsGogo(c.characterStatusId);
        }

        public static void Init_Postfix(Window __instance, CommandList __0, int __1, OwnedCharacterData __2)
        {
            try
            {
                if (!Hooks.IsA<Window>(__instance) || !Ours(Selected(__0, __1)) || IsGogo(__2)) return;
                var list = __instance.listController;
                if (list == null) return;
                __instance.SetMagicListKeyHelp(list.HasMultiPage(), false);
            }
            catch (Exception e) { Hooks.WarnOnce("ability-sort-help", e); }
        }

        public static void Update_Postfix(Window __instance, CommandList __0, int __1)
        {
            try
            {
                if (!Hooks.IsA<Window>(__instance) || (int)__instance.nextState != StateSelectMagic) return;
                var d = Selected(__0, __1);
                if (!Ours(d)) return;
                var list = __instance.listController;
                if (list == null || !list.gameObject.activeInHierarchy || IsGogo(list.TargetData)) return;
                if (!MenuKeys.Pressed(Key.Shortcut)) return;
                __instance.nextState = (Window.State)StateOrderly;
                AudioManager.Instance?.PlaySe(SystemSeDefine.ChoiceId, 0f, 0f, 0f);
                Last = $"Sort window opened on command {d.CurrentCommand.Id}";
                Hooks.NoteOnce("ability-sort", () => $"[kit] Abilities menu Sort opened on command {d.CurrentCommand.Id} (AbilitySort)");
            }
            catch (Exception e) { Hooks.WarnOnce("ability-sort", e); }
        }

        // --- the Sort window's choices ---------------------------------------------------------

        public static void Orderly_Postfix(Window __instance)
        {
            try
            {
                if (!Hooks.IsA<Window>(__instance)) return;
                var popup = __instance.orderlyController;
                if (popup == null) return;
                var d = Selected(__instance.commands, __instance.selectCommandIndex);
                int command = d?.CurrentCommand?.Id ?? 0;
                Option[] want = null;
                if (Ours(d)) options.TryGetValue(command, out want);
                if (want == null && openCommand == 0) return;   // the game's choices, as they stand
                Arrange(popup, want);
                openCommand = want == null ? 0 : command;
                popup.SetDefaultCursor();
            }
            catch (Exception e) { Hooks.WarnOnce("ability-sort-choices", e); }
        }

        static Option TypeOf(OrderlyCommandController c) => (Option)(int)(c?.commandData?.OrderlyType ?? 0);

        // want null: the game's choices back (order, places, shown, names); else only those, in that order
        static void Arrange(OrderlyControllerBase popup, Option[] want)
        {
            var list = popup.commandList;
            if (list == null || list.Count == 0) return;
            if (prefab == null || popupPtr != popup.Pointer || prefab.Count != list.Count)
            {
                if (openCommand != 0 && popupPtr == popup.Pointer) return;   // (never captured from an arranged window)
                popupPtr = popup.Pointer;
                prefab = new List<OrderlyCommandController>(); slots = new List<Vector3>(); siblings = new List<int>(); shown = new List<bool>();
                foreach (var c in list)
                {
                    prefab.Add(c); slots.Add(c.transform.localPosition);
                    siblings.Add(c.transform.GetSiblingIndex()); shown.Add(c.gameObject.activeSelf);
                }
            }
            var order = new List<OrderlyCommandController>();
            if (want == null) order.AddRange(prefab);
            else foreach (var o in want) { var c = prefab.FirstOrDefault(x => TypeOf(x) == o); if (c != null && !order.Contains(c)) order.Add(c); }
            list.Clear();
            foreach (var c in order) list.Add(c);
            foreach (var c in prefab) if (!order.Contains(c)) list.Add(c);
            var sibs = siblings.OrderBy(x => x).ToList();
            for (int i = 0; i < prefab.Count; i++)
            {
                var c = list[i];
                int at = want == null ? i : (i < order.Count ? i : -1);
                if (want == null)
                {
                    c.transform.localPosition = slots[i];
                    c.gameObject.SetActive(shown[i]);
                    popup.SetCommandsName(c);
                }
                else if (at >= 0)
                {
                    c.transform.localPosition = slots[at];
                    c.gameObject.SetActive(true);
                    if (Labels.TryGetValue(TypeOf(c), out var name)) c.view?.SetNameText(name);
                }
                else c.gameObject.SetActive(false);
            }
            for (int i = 0; i < list.Count; i++) list[i].transform.SetSiblingIndex(sibs[i]);
        }

        public static void Help_Postfix(OrderlyControllerBase __instance, OrderlyType __0)
        {
            try
            {
                if (openCommand == 0 || __instance == null || __instance.Pointer != popupPtr) return;
                if (Help.TryGetValue((Option)(int)__0, out var text) && __instance.descriptionText != null) __instance.descriptionText.text = text;
            }
            catch (Exception e) { Hooks.WarnOnce("ability-sort-help-text", e); }
        }

        // Name on our lists: the game sorts by ID, then this re-sorts by the names shown
        [ThreadStatic] static bool byName;

        public static void Sort_Prefix(global::Last.Data.Master.Command __1, ref OrderlyType __3)
        {
            byName = false;
            if ((int)__3 != (int)Option.Name || __1 == null || !commands.Contains(__1.Id)) return;
            byName = true;
            __3 = (OrderlyType)(int)Option.Id;
        }

        public static void Sort_Postfix(int __0, global::Last.Data.Master.Command __1,
            Il2CppSystem.Collections.Generic.Dictionary<global::Last.Data.Master.Command, Il2CppSystem.Collections.Generic.List<OwnedAbility>> __result)
        {
            if (!byName) return;
            byName = false;
            try
            {
                if (__result == null || __1 == null) return;
                Il2CppSystem.Collections.Generic.List<OwnedAbility> sorted = null;
                foreach (var kv in __result) if (kv.Key != null && kv.Key.Id == __1.Id) sorted = kv.Value;
                if (sorted == null) return;
                Reorder(sorted, ByName(sorted));
                // the character's stored list (the battle menu's order) the same way
                var owned = UserDataManager.Instance()?.OwnedCharacterList;
                if (owned != null)
                    foreach (var c in owned)
                        if (c != null && c.Id == __0 && c.AbilityDictionary != null)
                            foreach (var kv in c.AbilityDictionary)
                                if (kv.Key != null && kv.Key.Id == __1.Id && kv.Value != null && kv.Value.Pointer != sorted.Pointer)
                                    Reorder(kv.Value, ByName(kv.Value));
                Last = $"sorted command {__1.Id} by name";
            }
            catch (Exception e) { Hooks.WarnOnce("ability-sort-name", e); }
        }

        static List<OwnedAbility> ByName(Il2CppSystem.Collections.Generic.List<OwnedAbility> list)
        {
            var items = new List<OwnedAbility>();
            foreach (var a in list) items.Add(a);
            return items.Select((a, i) => (a, i)).OrderBy(x => NameOf(x.a), StringComparer.CurrentCultureIgnoreCase)
                        .ThenBy(x => x.i).Select(x => x.a).ToList();
        }

        static void Reorder(Il2CppSystem.Collections.Generic.List<OwnedAbility> list, List<OwnedAbility> order)
        {
            list.Clear();
            foreach (var a in order) list.Add(a);
        }

        static string NameOf(OwnedAbility a)
        {
            var mes = a?.Content?.MesIdName;
            var text = string.IsNullOrEmpty(mes) ? "" : GameText.Get(mes) ?? "";
            return System.Text.RegularExpressions.Regex.Replace(text, "<[^>]*>", "").Trim();
        }

        // --- a list that keeps the game's own order -------------------------------------------
        //
        // The game puts a newly learned ability at the end of the character's list (AbilityUtility.SetTargetAbilityList adds
        // it to the AbilityDictionary's list), so a list shows the order of learning until the player sorts it. The SNES's
        // lists have a fixed order. KeepOrder(command, on): while on() says so, a list nobody rearranged stays in the
        // abilities' sort order (Ability.SortId) when the game makes it or adds to it. A list the player put in another
        // order (Custom, Learned, Name) is left as it is. Added 2026-12-27.

        static readonly Dictionary<int, Func<bool>> kept = new Dictionary<int, Func<bool>>();
        public static int Kept;          // tests: how often a list was put back in order

        public static void KeepOrder(Harmony h, int command, Func<bool> on)
        {
            if (kept.Count == 0)
                Hooks.Patch(h, typeof(global::Last.Systems.AbilityUtility), "SetTargetAbilityList", typeof(AbilitySort),
                    prefix: nameof(Keep_Prefix), postfix: nameof(Keep_Postfix));
            kept[command] = on;
        }

        // the kit's own additions to a character's lists (StartSkills.Teach), which don't pass the game's method
        public static void KeepingOrder(OwnedCharacterData c, Action add)
        {
            Keep_Prefix(c, out var arranged);
            add();
            Keep_Postfix(c, arranged);
        }

        // the kept commands' lists that aren't in order before the game adds to them: the player's own arrangement
        public static void Keep_Prefix(OwnedCharacterData __0, out HashSet<int> __state)
        {
            __state = null;
            try
            {
                foreach (var (command, list) in KeptLists(__0))
                    if (!AbilityOrder.InOrder(SortIds(list))) (__state ??= new HashSet<int>()).Add(command);
            }
            catch (Exception e) { Hooks.WarnOnce("ability-keep-order", e); }
        }

        public static void Keep_Postfix(OwnedCharacterData __0, HashSet<int> __state)
        {
            try
            {
                foreach (var (command, list) in KeptLists(__0))
                {
                    if (__state != null && __state.Contains(command)) continue;
                    var ids = SortIds(list);
                    if (AbilityOrder.InOrder(ids) || ids.Contains(null)) continue;
                    var items = new List<OwnedAbility>();
                    foreach (var a in list) items.Add(a);
                    Reorder(list, AbilityOrder.Order(ids).Select(i => items[i]).ToList());
                    Kept++;
                    Last = $"command {command} of character {__0.characterStatusId} kept in order ({items.Count} abilities)";
                }
            }
            catch (Exception e) { Hooks.WarnOnce("ability-keep-order", e); }
        }

        static List<(int, Il2CppSystem.Collections.Generic.List<OwnedAbility>)> KeptLists(OwnedCharacterData c)
        {
            var found = new List<(int, Il2CppSystem.Collections.Generic.List<OwnedAbility>)>();
            if (c?.AbilityDictionary == null || !kept.Values.Any(on => on())) return found;
            foreach (var kv in c.AbilityDictionary)
                if (kv.Key != null && kv.Value != null && kept.TryGetValue(kv.Key.Id, out var on) && on()) found.Add((kv.Key.Id, kv.Value));
            return found;
        }

        static List<int?> SortIds(Il2CppSystem.Collections.Generic.List<OwnedAbility> list)
        {
            var ids = new List<int?>();
            foreach (var a in list) ids.Add(a?.Ability?.SortId);      // null: an empty place in the player's own order
            return ids;
        }

        // --- harness ------------------------------------------------------------------------

        static string HarnessState(string[] a)
        {
            var lines = new List<string> { $"abilitysort: commands [{string.Join(" ", commands.OrderBy(x => x))}]; last: {(Last == "" ? "-" : Last)}" };
            try
            {
                var w = UnityEngine.Object.FindObjectOfType<Window>();
                if (w == null || !w.gameObject.activeInHierarchy) lines.Add("window: closed");
                else
                {
                    var d = Selected(w.commands, w.selectCommandIndex);
                    var shown = new List<int>();
                    var l = w.listController?.AbilityList;
                    if (l != null) foreach (var x in l) if (x?.Ability != null) shown.Add(x.Ability.Id);
                    var cmds = new List<string>();
                    if (w.commands != null) foreach (var c in w.commands) cmds.Add(c?.CurrentCommand?.Id.ToString() ?? "stones");
                    lines.Add($"window: commands [{string.Join(" ", cmds)}] at {w.selectCommandIndex}");
                    lines.Add($"window: state {(int)w.nextState}, command {d?.CurrentCommand?.Id.ToString() ?? "-"}, " +
                              $"character {w.listController?.TargetData?.characterStatusId.ToString() ?? "-"}, list [{string.Join(" ", shown)}]");
                }
                var pop = w != null ? w.orderlyController : null;
                if (pop != null && pop.gameObject.activeInHierarchy && pop.commandList != null)
                {
                    var names = new List<string>();
                    foreach (var c in pop.commandList)
                        if (c != null && c.gameObject.activeSelf) names.Add($"{(int)TypeOf(c)}:{c.view?.nameText?.text}");
                    lines.Add($"sort window: [{string.Join(", ", names)}]; help: {pop.descriptionText?.text}");
                }
                // the battle menu's ability list (one controller for every ability command), when one is open
                var b = UnityEngine.Object.FindObjectOfType<Serial.FF6.UI.KeyInput.BattleQuantityAbilityInfomationController>();
                if (b != null && b.gameObject.activeInHierarchy)
                {
                    var ids = new List<int>();
                    if (b.dataList != null) foreach (var x in b.dataList) if (x?.Ability != null) ids.Add(x.Ability.Id);
                    lines.Add($"battle list: command {b.selectedCommand?.Id.ToString() ?? "-"}, [{string.Join(" ", ids)}]");
                }
                if (a.Length >= 2 && int.TryParse(a[0], out int sid) && int.TryParse(a[1], out int cid))
                {
                    OwnedCharacterData c = null;
                    var owned = UserDataManager.Instance()?.OwnedCharacterList;
                    if (owned != null) foreach (var x in owned) if (x != null && x.characterStatusId == sid) { c = x; break; }
                    if (c == null) lines.Add($"character {sid}: not in the party list");
                    else
                    {
                        var dict = new List<int>();
                        if (c.AbilityDictionary != null)
                            foreach (var kv in c.AbilityDictionary)
                                if (kv.Key != null && kv.Key.Id == cid && kv.Value != null)
                                    foreach (var x in kv.Value) if (x?.Ability != null && x.SkillLevel >= 100) dict.Add(x.Ability.Id);
                        var group = new HashSet<int>(dict);
                        var flat = new List<int>();
                        if (c.OwnedAbilityList != null)
                            foreach (var x in c.OwnedAbilityList) if (x?.Ability != null && group.Contains(x.Ability.Id)) flat.Add(x.Ability.Id);
                        lines.Add($"character {sid} command {cid}: dictionary [{string.Join(" ", dict)}], list [{string.Join(" ", flat)}]");
                    }
                }
            }
            catch (Exception e) { lines.Add($"FAILED: {e.GetType().Name}: {e.Message}"); }
            return string.Join("\n", lines);
        }
    }
}
