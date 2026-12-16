using System.Collections.Generic;
using System.Linq;
using HarmonyLib;
using Last.Data.Master;
using Last.Data.User;
using KeyWindow = Serial.FF6.UI.KeyInput.AbilityWindowController;
using KeyEntry = Serial.FF6.UI.KeyInput.AbilityWindowController.AbilityWindowCommandData;
using TouchWindow = Serial.FF6.UI.Touch.AbilityWindowController;
using TouchEntry = Serial.FF6.UI.Touch.AbilityWindowController.AbilityWindowCommandData;
using Serial.FF6.Management;

namespace PrKit.Ff6
{
    // The battle result reads learning.csv but the equipment provider has its own stock item
    // table. Use the loaded equipment rows for both rate and spell, including disabled rows.
    public static class EquipmentSpellLearning
    {
        const int EquipmentLearning = 4;
        const int AbilityContent = 4;
        static System.Func<bool> active;
        static bool On => active == null || active();

        // on: while it answers false the game's own learning stands (null: always on)
        public static bool Apply(Harmony harmony, System.Func<bool> on = null)
        {
            if (!Game.Require(PrGame.FF6)) return false;
            active = on;
            return new HookGroup(harmony, typeof(EquipmentSpellLearning), "equipment spell learning")
                .Add(typeof(EquipmentMagicData), "GetAcquisitionMagnification", postfix: nameof(Rate))
                .Add(typeof(EquipmentMagicData), "GetAbilityIdByEquipContentId", postfix: nameof(Spell))
                .Add(typeof(KeyWindow), "CreateCommandList", postfix: nameof(KeyMagic))
                .Add(typeof(TouchWindow), "CreateCommandList", postfix: nameof(TouchMagic))
                .Add(typeof(Serial.FF6.UI.KeyInput.AbilityContentListController), "ShowUseList", prefix: nameof(PreviewMagic))
                .Add(typeof(Serial.FF6.UI.Touch.AbilityContentListController), "ShowUseList", prefix: nameof(PreviewMagic))
                .Apply().Success;
        }

        static Learning Row(int item)
        {
            var rows = MasterManager.Instance?.GetList<Learning>();
            if (rows == null) return null;
            foreach (var row in rows.Values)
                if (row != null && row.TypeId == EquipmentLearning && row.Value1 == item) return row;
            return null;
        }

        public static void Rate(int __0, ref int __result)
        {
            if (!On) return;
            var row = Row(__0);
            if (row != null) __result = row.Value2;
        }

        public static void Spell(int __0, ref int __result)
        {
            if (!On) return;
            var row = Row(__0);
            if (row == null) return;
            __result = row.Value2 > 0 ? SpellId(MasterManager.Instance, row) : 0;
        }

        static int SpellId(MasterManager mm, Learning row)
        {
            var content = mm.GetData<Content>(row.ContentId);
            return content?.TypeId == AbilityContent ? content.TypeValue : 0;
        }
        // Someone learning their first spell from equipment has no battle Magic command yet.
        // Give the Abilities menu its usual Magic page so it can draw the native percentage row.
        static IEnumerable<OwnedAbility> Progress(OwnedCharacterData character)
        {
            var mm = MasterManager.Instance;
            var rows = mm?.GetList<Learning>();
            if (character?.OwnedAbilityList == null || rows == null) yield break;
            foreach (var owned in character.OwnedAbilityList)
            {
                if (owned?.Ability == null || owned.SkillLevel <= 0 || owned.SkillLevel >= 100) continue;
                foreach (var row in rows.Values)
                {
                    if (row == null || row.TypeId != EquipmentLearning || row.Value2 <= 0 ||
                        SpellId(mm, row) != owned.Ability.Id) continue;
                    yield return owned;
                    break;
                }
            }
        }

        static Command ProgressCommand(OwnedCharacterData character) => Progress(character).Any()
            ? MasterManager.Instance.GetData<Command>(AbilitySort.Magic)
            : null;

        public static void PreviewMagic(OwnedCharacterData __0, Command __1)
        {
            var groups = __0?.AbilityDictionary;
            if (!On || __1?.Id != AbilitySort.Magic || groups == null) return;
            groups.TryGetValue(__1, out var group);
            // The native field list can use the command's group instead of the flat
            // spell list. Keep progress in that view without adding a battle command.
            foreach (var spell in Progress(__0))
            {
                if (group == null)
                {
                    group = new Il2CppSystem.Collections.Generic.List<OwnedAbility>();
                    groups[__1] = group;
                }
                int index = 0;
                while (index < group.Count && group[index]?.Ability?.Id != spell.Ability.Id) index++;
                if (index == group.Count) group.Add(spell);
                else if (group[index].SkillLevel < spell.SkillLevel) group[index] = spell;
            }
        }

        public static void KeyMagic(OwnedCharacterData __0, Il2CppSystem.Collections.Generic.List<KeyEntry> __result)
        {
            if (!On || __result == null) return;
            foreach (var entry in __result) if (entry?.CurrentCommand?.Id == AbilitySort.Magic) return;
            var command = ProgressCommand(__0);
            if (command != null) __result.Add(new KeyEntry { CurrentCommand = command, CurrentType = KeyEntry.Type.Command });
        }

        public static void TouchMagic(OwnedCharacterData __0, Il2CppSystem.Collections.Generic.List<TouchEntry> __result)
        {
            if (!On || __result == null) return;
            foreach (var entry in __result) if (entry?.CurrentCommand?.Id == AbilitySort.Magic) return;
            var command = ProgressCommand(__0);
            if (command != null) __result.Add(new TouchEntry { CurrentCommand = command, CurrentType = TouchEntry.Type.Command });
        }
    }
}
