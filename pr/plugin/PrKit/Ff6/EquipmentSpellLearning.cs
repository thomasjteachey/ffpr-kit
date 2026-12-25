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

        static System.Func<OwnedCharacterData, int[]> innate;

        // on: while it answers false the game's own learning stands (null: always on)
        // unworn: items (content ids) that teach a character their spells though no slot holds them (an innate relic)
        public static bool Apply(Harmony harmony, System.Func<bool> on = null, System.Func<OwnedCharacterData, int[]> unworn = null)
        {
            if (!Game.Require(PrGame.FF6)) return false;
            active = on;
            innate = unworn;
            var hooks = new HookGroup(harmony, typeof(EquipmentSpellLearning), "equipment spell learning");
            if (unworn != null)
                hooks.Add(typeof(Last.Systems.StatusUpProvider), "Execution", prefix: nameof(TeachUnworn), finalizer: nameof(TaughtUnworn));
            return hooks
                .Add(typeof(EquipmentMagicData), "GetAcquisitionMagnification", postfix: nameof(Rate))
                .Add(typeof(EquipmentMagicData), "GetAbilityIdByEquipContentId", postfix: nameof(Spell))
                .Add(typeof(KeyWindow), "CreateCommandList", postfix: nameof(KeyMagic))
                .Add(typeof(TouchWindow), "CreateCommandList", postfix: nameof(TouchMagic))
                .Add(typeof(Serial.FF6.UI.KeyInput.AbilityContentListController), "ShowUseList", prefix: nameof(PreviewMagic))
                .Add(typeof(Serial.FF6.UI.Touch.AbilityContentListController), "ShowUseList", prefix: nameof(PreviewMagic))
                .Apply().Success;
        }

        // The equipment rows by item, and the spells they teach, read once per loaded table (a port
        // loaded without a restart brings a new one). The menus ask for each owned spell on every redraw.
        static System.IntPtr cachedTable;
        static int cachedCount = -1;
        static readonly Dictionary<int, Learning> byItem = new Dictionary<int, Learning>();
        static readonly HashSet<int> taughtSpells = new HashSet<int>();

        static bool Load()
        {
            var mm = MasterManager.Instance;
            var rows = mm?.GetList<Learning>();
            if (rows == null) return false;
            if (rows.Pointer == cachedTable && rows.Count == cachedCount) return true;
            byItem.Clear();
            taughtSpells.Clear();
            foreach (var row in rows.Values)
            {
                if (row == null || row.TypeId != EquipmentLearning) continue;
                if (!byItem.ContainsKey(row.Value1)) byItem[row.Value1] = row;
                if (row.Value2 > 0)
                {
                    int spell = SpellId(mm, row);
                    if (spell > 0) taughtSpells.Add(spell);
                }
            }
            cachedTable = rows.Pointer;
            cachedCount = rows.Count;
            return true;
        }

        static Learning Row(int item) => Load() && byItem.TryGetValue(item, out var row) ? row : null;

        public static void Rate(int __0, ref int __result)
        {
            if (!On) return;
            var row = Row(__0);
            if (row != null) __result = twice.Contains(__0) ? 2 * row.Value2 : row.Value2;
        }

        public static void Spell(int __0, ref int __result)
        {
            if (!On) return;
            var row = Row(__0);
            if (row == null) return;
            __result = row.Value2 > 0 ? SpellId(MasterManager.Instance, row) : 0;
        }

        // The battle result walks learning.csv and asks the character's slots for each row's item, so while it runs a
        // slot whose own item teaches nothing reports the unworn item's content.
        public sealed class Lent { public OwnedItemData Item; public Content Was, Now; }
        static readonly HashSet<int> twice = new HashSet<int>();   // worn and innate: both count

        public static void TeachUnworn(OwnedCharacterData target, out List<Lent> __state)
        {
            __state = null;
            try
            {
                if (!On || innate == null || target?.EquipmentData == null) return;
                var teaching = new Queue<int>();
                foreach (int id in innate(target) ?? System.Array.Empty<int>())
                {
                    if (!Teaches(id)) continue;
                    bool worn = false;
                    foreach (var slot in target.EquipmentData) worn |= slot.Value?.ContentId == id;
                    if (worn) twice.Add(id);
                    else teaching.Enqueue(id);
                }
                if (teaching.Count == 0) return;
                foreach (var slot in target.EquipmentData)
                {
                    var item = slot.Value;
                    if (teaching.Count == 0 || item?.Content == null || Teaches(item.ContentId)) continue;
                    var now = MasterManager.Instance.GetData<Content>(teaching.Dequeue());
                    if (now == null) continue;
                    (__state ??= new List<Lent>()).Add(new Lent { Item = item, Was = item.Content, Now = now });
                    item.Content = now;
                }
            }
            catch (System.Exception e) { Hooks.WarnOnce("equipment-learning.unworn", e); }
        }

        public static System.Exception TaughtUnworn(List<Lent> __state, System.Exception __exception)
        {
            twice.Clear();
            try
            {
                if (__state != null)
                    foreach (var l in __state)
                        if (l.Item.Content?.Pointer == l.Now.Pointer) l.Item.Content = l.Was;
            }
            catch (System.Exception e) { Hooks.WarnOnce("equipment-learning.unworn-return", e); }
            return __exception;
        }

        static bool Teaches(int item) => Row(item)?.Value2 > 0;

        static int SpellId(MasterManager mm, Learning row)
        {
            var content = mm.GetData<Content>(row.ContentId);
            return content?.TypeId == AbilityContent ? content.TypeValue : 0;
        }
        // Someone learning their first spell from equipment has no battle Magic command yet.
        // Give the Abilities menu its usual Magic page so it can draw the native percentage row.
        static IEnumerable<OwnedAbility> Progress(OwnedCharacterData character)
        {
            if (character?.OwnedAbilityList == null || !Load()) yield break;
            foreach (var owned in character.OwnedAbilityList)
            {
                if (owned?.Ability == null || owned.SkillLevel <= 0 || owned.SkillLevel >= 100) continue;
                if (taughtSpells.Contains(owned.Ability.Id)) yield return owned;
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
