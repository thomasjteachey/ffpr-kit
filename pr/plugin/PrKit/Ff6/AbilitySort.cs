using System;
using System.Collections.Generic;
using System.Linq;
using HarmonyLib;
using Last.Data.User;
using Last.Management;
using Last.Defaine.Audio;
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
    public static class AbilitySort
    {
        public const int Magic = 7, Lore = 17, Dance = 22, Rage = 23;   // the PR's command ids (command.csv)
        public const int StateSelectMagic = 2, StateOrderly = 6;   // AbilityWindowController.State
        static readonly HashSet<int> commands = new HashSet<int>();
        public static string Last = "";                           // the last list this hook opened the Sort window on

        public static IReadOnlyCollection<int> Commands => commands;

        public static void Apply(Harmony h, params int[] commandIds)
        {
            bool first = commands.Count == 0;
            foreach (int id in commandIds) if (id != Magic) commands.Add(id);
            if (!first || commands.Count == 0) return;
            Hooks.Patch(h, typeof(Window), "InitUseList", typeof(AbilitySort), postfix: nameof(Init_Postfix));
            Hooks.Patch(h, typeof(Window), "UpdateUseList", typeof(AbilitySort), postfix: nameof(Update_Postfix));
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
